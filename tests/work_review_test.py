"""Offline catalogue and review tests. All accounts and counters are fictional."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import work_review
from platform_accounts import PlatformAccounts
from storage import Store


START = 1700000000
ROUTE = '/api/work-review'


def video(iid='101', **changes):
    item = dict(aweme_id=iid, published_at=START, created_at=START - 86400, status='published',
                title='纸飞机教程', duration=60000, play_count=1000, digg_count=30,
                collect_count=20, share_count=3, comment_count=8)
    return {**item, **changes}


class ReviewTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'trial.db'
        self.db = Store()
        self.addCleanup(self.db.close)
        self.demo = False
        self.clock = patch('time.time', return_value=START).start()
        self.addCleanup(patch.stopall)
        self.restart()

    def restart(self):
        if self.db.ready:
            self.db.close()
        self.db.open(self.path)
        self.platforms = PlatformAccounts(self.db, lambda: self.path.parent, lambda: self.demo)
        get, post = {}, {}
        self.ai = Mock(side_effect=AssertionError('unexpected external call'))
        work_review.install(db=self.db, platforms=self.platforms, get_routes=get, post_routes=post,
                            analyze=self.ai, deepseek=self.ai, is_demo=lambda: self.demo)
        self.read, self.save = get[ROUTE], post[ROUTE]

    def sync(self, hours, *items, owner='fiction'):
        self.clock.return_value = START + int(hours * 3600)
        with patch('platform_bridge.read_archive', return_value=dict(owner=owner, items=list(items))):
            return self.platforms.read(dict(profile='local', platform='douyin'))

    def first(self):
        return self.read({})['works'][0]

    def test_restart_retry_and_windows(self):
        self.assertIn('授权', self.read({})['message'])
        self.sync(23.99, video())
        self.assertEqual(self.first()['points'][0]['state'], '未到期')
        self.sync(24.5, video(share_count=None))
        self.restart()
        self.sync(25, video(play_count=5000))
        self.sync(74, video())
        self.sync(168, video(collect_count=0))
        first, second, final = self.first()['points']
        self.assertEqual(first['sample']['ts'], START + 88200)
        self.assertEqual(first['sample']['plays'], 1000)
        self.assertIsNone(first['sample']['shares'])
        self.assertEqual(second['state'], '漏采')
        self.assertIsNone(second['sample'])
        self.assertEqual(final['value'], 0)
        self.assertEqual(self.db.one('SELECT COUNT(*) FROM creation_samples')[0], 2)
        self.ai.assert_not_called()

    def test_rejected_and_ineligible(self):
        self.sync(24, video(status='scheduled'), video('102', published_at=None), video('103', status='private'))
        self.assertEqual(self.first()['points'][0]['state'], '发布时间缺失')
        self.assertEqual(self.sync(24, video(), owner='other')[0], 409)
        self.assertEqual(self.sync(24, video('555'))[0], 409)
        self.assertFalse(self.db.query('SELECT * FROM creation_samples'))
        self.db.set('auth', {'logged_in': False})
        self.assertTrue(self.read({})['unauthorized'])
        self.assertEqual(self.save(dict(itemId='103', goal='方法'))[0], 400)

    def test_comments_are_not_catalogue_samples(self):
        self.sync(200, video())
        for hours, total in [(23.9, 5), (74, 9), (168.1, 12)]:
            self.db.execute('INSERT INTO comment_totals VALUES(?,?,?)', ('101', START + int(hours * 3600), total))
        for index, uid in enumerate(['hidden-user', 'hidden-user', '', 'author']):
            self.db.execute('INSERT INTO comments(cid,item_id,text,is_me,uid) VALUES(?,?,?,?,?)',
                            (str(index), '101', '怎么做 @someone', index == 3, uid))
        self.db.execute("INSERT INTO my_replies VALUES('0','ok',1,'101','list')")
        work = self.first()
        self.assertEqual([point['history'] and point['history']['total'] for point in work['points']], [5, None, 12])
        self.assertTrue(all(point['sample'] is None for point in work['points']))
        self.assertEqual((work['catalogue'], work['api']['total'], work['messages'], work['viewers'],
                          work['unknown'], work['replies']), (8, 12, 3, 1, 1, 1))
        self.assertNotIn('hidden-user', json.dumps(work))
        self.assertNotIn('someone', json.dumps(work))

    def test_comparison_and_previous(self):
        earlier = [video(str(index), published_at=START - 600, collect_count=index) for index in (3, 5, 9)]
        earlier += [video('12', published_at=START - 500, duration=180000),
                    video('14', published_at=START - 400, title='我的经历')]
        self.sync(168, video(), *earlier)
        self.assertEqual(self.first()['baseline'], 5)
        self.assertIn('高于', self.first()['hint'])
        self.assertEqual(self.save(dict(itemId='101', goal='方法', previous='101'))[0], 400)
        self.save(dict(itemId='101', goal='方法', previous='5'))
        self.restart()
        self.assertIn('方向支持', self.first()['check'])
        self.save(dict(itemId='101', goal='变现', previous='5'))
        self.assertIsNone(self.first()['points'][2]['value'])
        self.assertEqual(self.first()['check'], '待验证')

    def test_question_counts_exclude_author_and_later_rows(self):
        self.sync(24, video(title='我的经历'))
        self.db.execute('INSERT INTO comment_totals VALUES(?,?,?)', ('101', START + 86400, 6))
        for index, uid in enumerate(['one', 'one', 'two', 'author', 'later']):
            self.db.execute('INSERT INTO comments(cid,item_id,text,is_me,uid,first_seen) VALUES(?,?,?,?,?,?)',
                            (str(index), '101', '怎么折' if index != 2 else '好看', index == 3, uid,
                             START + (90000 if index == 4 else 500)))
        self.assertEqual(self.first()['points'][0]['value'], 1)

    def test_demo_is_read_only(self):
        self.demo = True
        self.db.execute('INSERT INTO works(item_id,created,label,ord) VALUES(?,?,?,0)', ('99', START, '演示教程'))
        self.clock.return_value = START + 90000
        self.assertTrue(self.read({})['demo'])
        self.assertEqual(self.first()['points'][0]['value'], 10)
        self.assertFalse(self.db.query('SELECT * FROM creation_samples'))


if __name__ == '__main__':
    unittest.main()
