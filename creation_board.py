"""Local creator topics. No platform or model calls."""

import hashlib
import json
import re
import time
import uuid
from datetime import date


def clean(value, limit=300):
    return value.strip()[:limit] if isinstance(value, str) else ''


def lead(kind, ref, text, reason='', stamp=0, work=''):
    text = clean(text, 500)
    key = re.sub(r'[\W_]', '', text.lower()).replace('如何', '怎么')
    key = re.sub('^(请问一下|请问|想问一下)|[呢呀啊吗]$', '', key)
    title = text[:100]
    books = sorted(set(re.findall(r'(?<!\d)\d{3,4}(?!\d)', key)))
    if 0 < len(books) <= 2 and len(key) <= 100 and re.search('基础|强化|刷题|习题|做题|写完|刷完|加量|加一本|顺序', key):
        if re.search('加量|加一本|补一本|再来一本|还要[开刷做写]|还需要[刷做写]|再加|要不要加', key):
            key = 'extra:' + '+'.join(books)
            title = '、'.join(books) + '：刷完一本，还要不要加量？'
            reason = '用剩下的错题判断，是继续复盘还是再开一本。'
        elif len(books) == 1 and '基础' in key and '强化' in key and re.search('每章|逐章|按章|顺序|先.*再|一起做', key):
            key = 'order:' + books[0]
            title = books[0] + ' 基础和强化，怎么排顺序？'
            reason = '做完第一章基础，是翻到下一章，还是接着做本章强化？'
    if not reason or reason == title:
        if re.search('画质|清晰度|糊了', text):
            reason = '把原片和发布后的同一帧放大对照，看看细节丢在哪一步。'
        elif re.search('副业|赚到钱|能回本', text):
            reason = '用一笔真实收支，算清扣掉成本和工时后还剩多少。'
        elif re.search('平替|带不动|配置不够', text):
            reason = '同一个任务换个轻量工具做，比较耗时和最后的效果。'
        elif re.search('怎么操作|详细教程|再讲细', text):
            reason = '只重演观众卡住的那一步，停下来给他看该点哪里。'
        elif re.search('划算|年卡|月卡', text):
            reason = '按每月实际用几次算笔账，找出两种买法的分界线。'
        elif re.search('还是|哪个|哪一|区别|怎么选', text):
            reason = '观众在两个选项间犹豫，给出一个能自己判断的条件。'
        elif re.search('怎么办|打不开|失败|不懂|不会', text):
            reason = '观众卡在具体一步，演示一次从出错到解决的过程。'
        elif kind == '留言':
            reason = '有观众直接提问，讲清他现在可以先做哪一步。'
        elif kind == '雷达':
            reason = '这批雷达样本提到了这个问题，可以用自己的例子补充。'
    return dict(kind=kind, ref=ref, text=text, key=key, title=title, reason=clean(reason) or text[:300],
                stamp=stamp or 0, work='douyin:' + work if work else '')


def add_card(cards, source, target=None, expires=0):
    card = target or next((row for row in cards if source['ref'] in row['sources']), None)
    if not card:
        card = next((row for row in cards if row['stage'] != 'published' and source['key'] == row['key']), None)
    if not card:
        card = dict(id=uuid.uuid4().hex, title=source['title'], reason=source['reason'], key=source['key'], sources={},
                    stage='option', goal='', metric='', expires=expires, rev=0)
        cards.append(card)
    if source['ref'] not in card['sources']:
        card['sources'][source['ref']] = source
        if source.get('metric') and not card['metric']:
            card['metric'] = source['metric']
        card['rev'] += 1
    return card


class CreationBoard:
    def __init__(self, db, platforms, library, is_demo):
        self.db, self.platforms, self.library, self.is_demo = db, platforms, library, is_demo
        self.checked = None

    def scope(self):
        owner = 'demo' if self.is_demo() else self.platforms.douyin_owner()
        if not owner:
            snapshot = self.platforms.browser_snapshot(self.platforms.preferred_profile(), 'douyin') or {}
            tracked = {row['item_id'] for row in self.db.query('SELECT item_id FROM works WHERE ord<999')}
            if any(item.get('aweme_id') in tracked for item in snapshot.get('items', [])):
                owner = snapshot.get('owner')
        owner = owner or 'local'
        return 'creation:douyin:' + hashlib.sha256(str(owner).encode()).hexdigest()

    def sources(self, search=''):
        result = []
        rows = self.db.query('''SELECT cid,item_id,text,ctime FROM comments WHERE is_me=0
            AND instr(text,?)>0 ORDER BY ctime DESC LIMIT 1500''', (search,))
        for row in rows:
            text = re.sub(r'@\S+', '', row['text']).strip()
            if text and (search or re.search('[?？吗]|怎么|如何|还是|要不要|能不能|求问', text)):
                result.append(lead('留言', 'comment:' + row['cid'], text, stamp=row['ctime'], work=row['item_id']))
        for row in self.library.view(False, [])['ideas']:
            result.append(lead('收藏', 'work:' + row['vid'], row['title'] or row['note'], row['note'], row['ts'], row['vid']))
        for row in self.db.query('''SELECT id,kind,title,ts,data FROM an_reports
                WHERE COALESCE(json_extract(params,'$.platform'),'douyin')='douyin' AND key NOT LIKE '小红书:%'
                ORDER BY ts DESC LIMIT 40'''):
            kind = '雷达' if row['kind'] == 'radar' else '报告'
            ref = 'report:' + str(row['id'])
            result.append(lead(kind, ref, row['title'], stamp=row['ts']))
            for block in json.loads(row['data']).get('blocks', []):
                if block.get('t') not in ('quotes', 'items', 'bars'):
                    continue
                for item in block.get('items') or block.get('rows') or []:
                    if not isinstance(item, dict):
                        continue
                    text = item.get('title') or item.get('name') or item.get('text')
                    if not isinstance(text, str):
                        continue
                    work = item.get('vid') or (item.get('vids') or [''])[0]
                    identifier = ref + ':' + hashlib.sha256((str(work) + text).encode()).hexdigest()[:16]
                    result.append(lead(kind, identifier, text, item.get('text'), row['ts'], str(work)))
        return [item for item in result if item['key'] and search in item['text']]

    def works(self):
        if self.is_demo():
            return self.db.query('SELECT item_id,label AS title,created AS published FROM works ORDER BY created DESC')
        snapshot = self.platforms.browser_snapshot(self.platforms.preferred_profile(), 'douyin') or {}
        if not snapshot.get('owner') or snapshot['owner'] != self.platforms.douyin_owner():
            return []
        return sorted([dict(item_id=str(item['aweme_id']), title=item.get('title'), published=item['published_at'])
                       for item in snapshot['items'] if item.get('status') in ('published', 0, '0')
                       and type(item.get('published_at')) is int and 0 < item['published_at'] <= time.time()],
                      key=lambda row: -row['published'])

    def daily(self):
        today = date.today()
        if self.checked == today:
            return
        with self.db.transaction():
            scope = self.scope()
            board = self.db.get(scope, {'cards': []})
            if board.get('day') != today.isoformat() or not board.get('grid'):
                self.replenish(board, today, self.sources(), int(time.time()))
                self.db.set(scope, board)
            self.checked = today

    @staticmethod
    def replenish(board, today, sources, now):
        week = today.strftime('%G-%V')
        cards = board['cards']
        available = sum(row['stage'] == 'option' and not row['expires'] for row in cards)
        room = max(0, 6 - available) if not board.get('grid') or board.get('week') != week or not available else 0
        board.update(day=today.isoformat(), week=week, grid=True)
        known = {row['key'] for row in cards}
        def priority(item):
            return 0 if item['key'].startswith('order:') else 1 if item['key'].startswith('extra:') else 2

        chosen = set()
        ordered = sorted(sources, key=priority)
        for source in ordered:
            hot = bool(re.search('今天|明天|今晚|截止|限时', source['text']))
            expiry = source['stamp'] + 86400 if hot else 0
            if hot and expiry <= now:
                continue
            if source['key'] not in known:
                if source['kind'] not in ('留言', '雷达') or len(source['text']) > 110 or len(source['key']) < 5:
                    continue
                if not source['key'].startswith(('order:', 'extra:')) and not re.search('怎么|如何|要不要|能不能|[？?]', source['text']):
                    continue
                if not hot:
                    category = priority(source)
                    if category < 2 and category in chosen:
                        continue
                    if not room:
                        continue
                    chosen.add(category)
                    room -= 1
                known.add(source['key'])
            if any(row['stage'] == 'published' and source['key'] == row['key'] for row in cards):
                continue
            add_card(cards, source, expires=expiry)

    def read(self, params):
        with self.db.transaction():
            scope = self.scope()
            if 'search' in params or 'sources' in params:
                return dict(scope=scope, sources=self.sources(clean(params.get('search'), 60)))
            board = self.db.get(scope, {'cards': []})
            if 'pending' in params:
                rows = [row for row in board['cards'] if row['stage'] in ('pending', 'writing')]
                return dict(demo=self.is_demo(), cards=sorted(rows, key=lambda row: row.get('queuedAt', 0)))
            return dict(scope=scope, cards=board['cards'], works=[dict(row) for row in self.works()])

    def write(self, body):
        if body.get('action') == 'check':
            self.daily()
            return self.read({})
        with self.db.transaction():
            scope = self.scope()
            if body.get('scope') != scope:
                return 409, {'message': '账号已变，请重新打开选题库。'}
            board = self.db.get(scope, {'cards': []})
            cards = board['cards']
            card = next((row for row in cards if row['id'] == body.get('id')), None)
            action = body.get('action')
            title = clean(body.get('title'), 120)
            if action in ('manual', 'review'):
                item = clean(body.get('itemId'), 80) if action == 'review' else ''
                if action == 'review' and not any(row['item_id'] == item for row in self.works()):
                    return 400, {'message': '请先核对复盘作品。'}
                source = lead('复盘' if item else '想法', '', title, work=item)
                if not source['key']:
                    return 400, {'message': '写下观众要解决的问题。'}
                source.update(title=title, metric=clean(body.get('metric')), ref=f"{action}:{item}:{source['key']}",
                              reason=clean(body.get('reason')) or source['reason'])
                card = add_card(cards, source)
            elif action == 'attach':
                source = next((entry for entry in self.sources(clean(body.get('search'), 60)) if entry['ref'] == body.get('ref')), None)
                if not source or (body.get('id') and (not card or card['stage'] == 'published')):
                    return 409, {'message': '来源或选题已变，请重新选择。'}
                card = add_card(cards, source, card)
            elif action in ('queue', 'unqueue'):
                allowed = ('option',) if action == 'queue' else ('pending', 'writing')
                if not card or card['stage'] not in allowed or body.get('rev') != card['rev']:
                    return 409, {'message': '选题有更新，请重新打开选题库。'}
                if action == 'queue':
                    card.update(stage='pending', queuedAt=time.time(), expires=0)
                else:
                    card.update(stage='option')
                    card.pop('queuedAt', None)
                card['rev'] += 1
            elif action == 'save' and card and card['stage'] != 'published':
                if body.get('rev') != card['rev']:
                    return 409, {'message': '选题有更新，请重新打开，避免覆盖修改。'}
                stage = body.get('stage')
                if not title or (stage not in ('option', 'ignored', 'published') and stage != card['stage']):
                    return 400, {'message': '请检查标题和进度。'}
                if stage == 'published':
                    work = next((row for row in self.works() if row['item_id'] == body.get('itemId')), None)
                    if not work or any(row.get('itemId') == work['item_id'] for row in cards):
                        return 409, {'message': '作品未确认发布或已经关联。'}
                    card.update(itemId=work['item_id'], published=work['published'], publishedTitle=work['title'])
                if stage == 'option' and (card['stage'] == 'ignored' or 0 < card['expires'] <= time.time()):
                    card['expires'] = 0
                card.update(title=title, reason=clean(body.get('reason')) or card['reason'], stage=stage,
                            goal=clean(body.get('goal')), metric=clean(body.get('metric')), rev=card['rev'] + 1)
            else:
                return 400, {'message': '请重新选择一张可编辑的卡。'}
            if action in ('manual', 'review', 'attach') and (card['stage'] == 'ignored' or
                    (card['stage'] == 'option' and 0 < card['expires'] <= time.time())):
                card.update(stage='option', expires=0, rev=card['rev'] + 1)
            self.db.set(scope, board)
            return dict(id=card['id'], cards=cards)
