import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from creation_board import CreationBoard, lead
from idea_library import IdeaLibrary
from storage import Store


class BoardTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'local.db'
        self.db = Store()
        self.db.open(self.path)
        self.addCleanup(self.db.close)
        self.platform = Mock()
        self.platform.douyin_owner.return_value = 'alpha'
        self.platform.browser_snapshot.return_value = dict(owner='alpha', items=[
            dict(aweme_id='11', status='published', published_at=1600000000, title='同名'),
            dict(aweme_id='12', status='draft', published_at=1600000000, title='同名')])
        self.board = CreationBoard(self.db, self.platform, IdeaLibrary(self.db), lambda: False)
        self.scope = self.board.scope()

    def post(self, action, **params):
        return self.board.write(dict(scope=self.scope, action=action, **params))

    def test_repeated_reports_and_rename(self):
        self.db.execute('INSERT INTO comments(cid,text,item_id) VALUES(?,?,?)', ('a','123基础强化每章一起做吗','11'))
        for platform in ('douyin', 'douyin', 'xiaohongshu'):
            data = dict(blocks=[dict(t='quotes', items=[dict(text='123基础强化怎么排顺序？',vid='22'),
                                                       dict(text='123刷完要不要加一本？',vid='22')])])
            self.db.execute('INSERT INTO an_reports(kind,key,title,params,data) VALUES(?,?,?,?,?)',
                            ('radar','test','虚构雷达',json.dumps(dict(platform=platform)),json.dumps(data)))
        cards = self.post('check')['cards']
        self.assertEqual([row['key'] for row in cards], ['order:123', 'extra:123'])
        self.assertEqual([len(row['sources']) for row in cards], [3, 2])
        first = cards[0]
        self.post('save', id=first['id'], rev=first['rev'], stage='option', title='新名字', goal='比较两种方案')
        self.post('queue', id=first['id'], rev=4)
        self.db.close()
        self.db.open(self.path)
        for source in self.board.sources('123'):
            self.post('attach', ref=source['ref'])
        cards = self.board.read({})['cards']
        self.assertEqual(len(cards), 2)
        self.assertEqual((cards[0]['title'], cards[0]['rev'], cards[0]['stage']), ('新名字', 5, 'pending'))
        self.assertEqual(self.post('save', id=first['id'], rev=3, stage='option', title='旧版本')[0], 409)

    def test_week_and_expiry(self):
        board = {'cards': []}
        sources = [lead('留言',str(index),f'练习题第{index}组怎么做？') for index in range(14)]
        sources.append(lead('留言','hot','今天限时怎么报名？', stamp=900))
        self.board.replenish(board, date(2026,12,14), sources, 1000)
        self.assertEqual(len(board['cards']), 7)
        hot = board['cards'][-1]
        self.assertEqual(hot['expires'], 87300)
        self.board.replenish(board, date(2026,12,15), sources, 90000)
        self.assertEqual(len(board['cards']), 7)
        for card in board['cards']:
            card['stage'] = 'ignored'
        self.board.replenish(board, date(2026,12,16), sources, 180000)
        self.assertEqual(len(board['cards']), 13)
        board['cards'][-1]['stage'] = 'pending'
        self.board.replenish(board, date(2026,12,21), sources, 700000)
        self.assertEqual(len(board['cards']), 14)

    def test_queue_order_and_undo(self):
        first = self.post('manual', title='第一题')['cards'][0]
        second = self.post('manual', title='第二题')['cards'][1]
        for card in (second, first):
            self.post('queue', id=card['id'], rev=card['rev'])
        self.assertEqual(self.post('queue', id=first['id'], rev=first['rev'])[0], 409)
        self.db.close()
        self.db.open(self.path)
        pending = self.board.read({'pending':'1'})['cards']
        self.assertEqual([row['title'] for row in pending], ['第二题', '第一题'])
        self.post('unqueue', id=second['id'], rev=pending[0]['rev'])
        self.assertEqual(self.board.read({'pending':'1'})['cards'], pending[1:])
        self.assertEqual(len(self.board.read({})['cards']), 2)

    def test_recover_ignored(self):
        first = self.post('manual', title='下次如何改')['cards'][0]
        self.post('save', id=first['id'], rev=first['rev'], title='换名字', stage='ignored')
        cards = self.post('review', title='下次怎么改？', itemId='11', metric='收藏')['cards']
        self.assertEqual(len(cards), 1)
        self.assertEqual((cards[0]['stage'], cards[0]['title'], cards[0]['metric']), ('option', '换名字', '收藏'))

    def test_review_and_link(self):
        for _ in range(2):
            result = self.post('review', title='下次如何改', itemId='11', metric='收藏', reason='只改一处')
        self.assertEqual(len(result['cards']), 1)
        args = dict(id=result['id'], rev=1, title='新题', stage='published')
        self.assertEqual(self.post('save', itemId='12', **args)[0], 409)
        linked = self.post('save', itemId='11', **args)['cards'][0]
        self.assertEqual(linked['published'], 1600000000)
        self.platform.douyin_owner.return_value = 'beta'
        self.assertEqual(self.board.read({})['cards'], [])
        self.assertEqual(self.board.works(), [])
        self.assertEqual(self.post('manual', title='误操作')[0], 409)

    def test_legacy_verified_overlap(self):
        self.platform.douyin_owner.return_value = None
        self.db.execute('INSERT INTO works(item_id,ord) VALUES(?,?)', ('11', 1))
        self.assertEqual(self.board.scope(), self.scope)
        self.assertEqual(self.board.works(), [])


if __name__ == '__main__':
    unittest.main()
