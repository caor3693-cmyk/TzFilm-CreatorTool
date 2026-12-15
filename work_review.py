"""Single-work reviews derived from the local Douyin archive."""

import re
import time
from statistics import median


HOURS = (24, 72, 168)
WINDOW = 7200
FIELDS = ('play_count', 'digg_count', 'collect_count', 'share_count', 'comment_count', 'duration')
GOALS = {
    '方法': ('每千播放收藏数', '把一个完整示例放在步骤前面'),
    '经历': ('独立追问人数（关键词初筛）', '结尾只问观众卡在哪一步'),
    '变现': ('可归因成交数', '给本期咨询设置单独的入口'),
    '待分类': ('每千播放收藏数', '在结尾加一张可保存的要点清单'),
}
QUESTION = re.compile(r'怎么|为什么|如何|哪[个里种一]|能否|可不可以|怎么办|是否|吗[？?。]?$')


def count(value):
    return value if type(value) is int and 0 <= value < 2**63 else None


def visible(item, now):
    return (item.get('status') in ('published', 0, '0') and item.get('aweme_id')
            and (count(item.get('published_at')) or 0) <= now)


def record(db, snapshot):
    owner, stamp = snapshot.get('owner'), snapshot['synced_at']
    if not owner:
        return
    for item in snapshot['items']:
        published = count(item.get('published_at'))
        if not published or not visible(item, stamp):
            continue
        for hours in HOURS:
            if 0 <= stamp - published - hours * 3600 < WINDOW:
                db.execute('''INSERT OR IGNORE INTO creation_samples
                    (scope,item,published,hours,ts,plays,likes,saves,shares,comments,duration)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?)''',
                           ('douyin:' + str(owner), item['aweme_id'], published, hours, stamp,
                            *(count(item.get(field)) for field in FIELDS)))


def infer(title):
    if re.search('亲历|我的经历|我曾|我当时|我的故事', title):
        return '经历'
    if re.search('教程|方法|步骤|怎么|如何|攻略|技巧|清单|复习|复盘', title):
        return '方法'
    return '待分类'


def timeline(published, now, samples, totals, rows, goal):
    result = []
    for hours in HOURS:
        due = published + hours * 3600 if published else None
        point = samples.get((published, hours))
        state = ('已采' if point else '发布时间缺失' if not due else '未到期' if now < due
                 else '等待同步' if now < due + WINDOW else '漏采')
        history = None
        if due and now >= due:
            history = min((row for row in totals if abs(row['ts'] - due) <= 3600),
                          key=lambda row: abs(row['ts'] - due), default=None)
        value = None
        if point and goal in ('方法', '待分类') and point['plays'] and point['saves'] is not None:
            value = round(point['saves'] * 1000 / point['plays'], 2)
        if point and goal == '经历' and history:
            seen = [row for row in rows if published <= (row['first_seen'] or 0) <= point['ts']]
            if seen and all(row['uid'] for row in seen):
                value = len({row['uid'] for row in seen if QUESTION.search(row['text'] or '')})
        result.append(dict(hours=hours, state=state, sample=point, history=history, value=value))
    return result


def project(db, item, now, samples, settings):
    iid = str(item['aweme_id'])
    published = count(item.get('published_at')) or None
    title = item.get('title') or '作品 ' + iid
    config = settings.get(iid, {})
    goal = config.get('goal') or infer(title)
    totals = [dict(row) for row in db.query('SELECT ts,total FROM comment_totals WHERE item_id=? ORDER BY ts DESC', (iid,))]
    rows = db.query('SELECT uid,text,first_seen FROM comments WHERE item_id=? AND is_me=0 ORDER BY first_seen DESC', (iid,))
    replies = db.one('SELECT COUNT(*) FROM my_replies WHERE item_id=?', (iid,))[0]
    work = db.one('SELECT polled,label FROM works WHERE item_id=?', (iid,))
    observed = bool(totals or rows or (work and work['polled']))
    known = len({row['uid'] for row in rows if row['uid']})
    quotes = [re.sub(r'https?://\S+|@\S+|[\w.+-]+@[\w.-]+|\d{5,}', '…', row['text'])[:100]
              for row in rows[:3] if row['text']]
    return dict(itemId=iid, title=(work and work['label']) or title, published=published,
                goal=goal, manual=bool(config), previous=config.get('previous', ''),
                catalogue=count(item.get('comment_count')), api=totals[0] if totals else None,
                messages=len(rows) if observed else None, viewers=known if observed else None,
                unknown=sum(not row['uid'] for row in rows), replies=replies if observed or replies else None,
                quotes=quotes, points=timeline(published, now, samples, totals, rows, goal))


def summarize(work, works):
    goal = work['goal']
    metric, action = GOALS[goal]
    latest = next((point for point in reversed(work['points']) if point['sample']), None)
    work.update(metric=metric, action=action, peers=[], baseline=None, check='待验证')
    if not latest:
        work['hint'] = '还没有到期采样。' if all(point['state'] == '未到期' for point in work['points']) else '缺少同期采样，不能判断表现。'
        return
    index = HOURS.index(latest['hours'])
    value = latest['value']
    duration = latest['sample']['duration']
    for other in works:
        if (goal == '待分类' or other['goal'] != goal or not other['published']
                or other['published'] >= work['published']):
            continue
        prior = other['points'][index]
        length = (prior['sample'] or {}).get('duration')
        if value is None or prior['value'] is None or not duration or not length or abs(length - duration) > duration * .25:
            continue
        work['peers'].append(dict(title=other['title'], value=prior['value'], ts=prior['sample']['ts']))
        if other['itemId'] == work['previous'] and index == 2:
            work['check'] = f"上期 {prior['value']}，本期 {value}，" + ('方向支持，不能确认因果' if value > prior['value'] else '未见提高')
    values = [peer['value'] for peer in work['peers']]
    if values:
        work['baseline'] = round(median(values), 2)
    stage = ('24 小时', '72 小时', '7 天')[index]
    if value is None:
        hint = f'{stage}缺少{metric}的有效数据。'
    elif len(values) < 3 or index < 2:
        hint = f'{stage}{metric} {value}，' + ('对照不足。' if len(values) < 3 else '先记录，等满 7 天。')
    else:
        relation = '高于' if value > work['baseline'] else '低于' if value < work['baseline'] else '等于'
        hint = f"7 天{metric} {value}，{relation}同类中位数 {work['baseline']}。"
    work['hint'] = hint


def install(*, db, platforms, get_routes, post_routes, analyze, deepseek, is_demo):
    def catalogue():
        if is_demo():
            return 'demo', None, [dict(aweme_id=row['item_id'], title=row['label'], published_at=row['created'],
                                       status='published') for row in db.query('SELECT * FROM works WHERE ord<999')]
        profile = platforms.preferred_profile()
        snapshot = platforms.browser_snapshot(profile, 'douyin') or {}
        owner = platforms.douyin_owner()
        if not owner or snapshot.get('owner') != owner:
            return None, None, []
        return 'douyin:' + str(owner), snapshot.get('synced_at'), snapshot['items']

    def reviews(query):
        now = int(time.time())
        with db.transaction():
            scope, stamp, items = catalogue()
            if not scope:
                return dict(works=[], message='尚无已核对的抖音账号目录，请检查授权并同步作品。')
            settings = db.get('review:' + scope, {})
            samples = {}
            for row in db.query('SELECT * FROM creation_samples WHERE scope=?', (scope,)):
                point = dict(row)
                point.pop('scope')
                samples.setdefault(row['item'], {})[row['published'], row['hours']] = point
            if is_demo():
                for index, item in enumerate(items):
                    published = item['published_at']
                    for hours in HOURS:
                        observed = published + hours * 3600 + 300
                        if observed <= now:
                            samples.setdefault(item['aweme_id'], {})[published, hours] = dict(
                                ts=observed, plays=hours * 100, likes=hours * 6, saves=hours * (index + 1),
                                shares=hours, comments=None, duration=90000)
            auth = db.get('auth') or {}
            works = [project(db, item, now, samples.get(str(item['aweme_id']), {}), settings)
                     for item in items if visible(item, now)]
        works.sort(key=lambda work: work['published'] or 0, reverse=True)
        for work in works:
            summarize(work, works)
        return dict(works=works, synced=stamp, demo=is_demo(),
                    unauthorized=not is_demo() and (auth.get('logged_in') is False or bool(auth.get('token_expired'))))

    def configure(body):
        iid, goal, previous = body.get('itemId'), body.get('goal'), body.get('previous', '')
        with db.transaction():
            scope, _, items = catalogue()
            now = int(time.time())
            dates = {str(item['aweme_id']): count(item.get('published_at')) or 0 for item in items if visible(item, now)}
            if (not scope or not isinstance(iid, str) or iid not in dates or not isinstance(goal, str)
                    or goal not in GOALS or not isinstance(previous, str)
                    or (previous and not 0 < dates.get(previous, 0) < dates[iid])):
                return 400, {'message': '请重新核对作品、目标和上期对照。'}
            settings = db.get('review:' + scope, {})
            settings[iid] = dict(goal=goal, previous=previous)
            db.set('review:' + scope, settings)
        return {'ok': True}

    platforms.set_catalogue_callback(lambda profile, snapshot: record(db, snapshot))
    get_routes['/api/work-review'] = reviews
    post_routes['/api/work-review'] = configure
