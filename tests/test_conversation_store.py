import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from time import monotonic

from agent.contracts import (
    AgentRequest, AgentTrace, AnalysisPlan, AppliedPlan, ClarificationResponse,
    ConversationState, DatasetRef, FailureResponse, Filter, ModelUsage, Option,
    Period, PortError, ReadQuery, Report, ReportColumn, ReportResponse, TraceStep,
)
from lobach_case.conversation_store import SQLiteConversationStore


def deadline():
    return monotonic() + 10


class ConversationStoreTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'history.sqlite3'
        self.store = SQLiteConversationStore(self.path)
        self.chat = self.store.create_chat('alice', deadline=deadline()).conversation_id
        self.dataset = DatasetRef('balances-a', 'revision-1')
        self.plan = AnalysisPlan('trend', 'assets', 'period')
        self.state = ConversationState(dataset=self.dataset, pending_plan=self.plan)
        self.request = AgentRequest(self.chat, 'turn-1', self.dataset.id, 'Покажи динамику активов')
        self.response = ClarificationResponse('За какой год?', ('period',),
            AgentTrace('turn-1', 10, dataset=self.dataset, plan=self.plan),
            (Option('2026', '2026 год'),))

    def save(self, **changes):
        args = dict(request=self.request, response=self.response, state=self.state, deadline=deadline())
        args.update(changes)
        return self.store.save_turn('alice', **args)

    def assert_code(self, code, fn, *args, **kwargs):
        with self.assertRaises(PortError) as caught:
            fn(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)

    def test_reopen_and_resume_clarification_with_typed_report(self):
        self.assertEqual(self.store.load('alice', self.chat, deadline=deadline()), ConversationState())
        saved_clarification = self.save()
        reopened = SQLiteConversationStore(self.path)
        state = reopened.load('alice', self.chat, deadline=deadline())
        self.assertEqual(state, replace(self.state, revision=1))
        self.assertEqual(reopened.history('alice', self.chat, deadline=deadline())[0].response, saved_clarification)
        self.assertEqual(saved_clarification.trace.steps[-1].stage, 'save')
        plan = replace(state.pending_plan, periods=(Period('2026-01-01', '2027-01-01'),),
                       filters=(Filter('currency', 'RUB'),))
        applied = AppliedPlan('trend', 'assets', 'period', plan.periods, None,
                              (Filter('metric', 'assets'), *plan.filters))
        request = AgentRequest(self.chat, 'turn-2', self.dataset.id, '2026, только RUB')
        response = ReportResponse(Report('trend', 'Активы', 'млн ₽',
            (ReportColumn('label', 'Месяц', 'month'), ReportColumn('value', 'Сумма', 'integer')),
            ({'label': '2026-01', 'value': 1200},)),
            AgentTrace('turn-2', 12, self.dataset, 'Учебный набор', applied,
                       ReadQuery('SELECT 1', ('RUB',)), 'SUM', 1,
                       (TraceStep('sql', 'ok', 1),), ModelUsage(1, 4, 20, 10)))
        saved_report = reopened.save_turn('alice', request, response,
                                          state=replace(state, pending_plan=None, previous_plan=plan),
                                          deadline=deadline())
        again = SQLiteConversationStore(self.path)
        self.assertEqual(again.history('alice', self.chat, deadline=deadline())[1].response, saved_report)
        self.assertEqual([step.stage for step in saved_report.trace.steps], ['sql', 'save'])
        self.assertIsInstance(again.history('alice', self.chat, deadline=deadline())[1].response.trace.plan, AppliedPlan)
        self.assertEqual(again.load('alice', self.chat, deadline=deadline()).previous_plan, plan)
        self.assertEqual(again.load('alice', self.chat, deadline=deadline()).revision, 2)

    def test_user_and_chat_isolation(self):
        self.save()
        other = self.store.create_chat('alice', deadline=deadline()).conversation_id
        bob = self.store.create_chat('bob', deadline=deadline()).conversation_id
        self.assertEqual(self.store.load('alice', other, deadline=deadline()), ConversationState())
        self.assertEqual(self.store.history('bob', bob, deadline=deadline()), ())
        self.assertEqual({c.conversation_id for c in self.store.list_chats('alice', deadline=deadline())}, {self.chat, other})
        for fn in (self.store.load, self.store.history):
            self.assert_code('not_found', fn, 'bob', self.chat, deadline=deadline())
            self.assert_code('not_found', fn, 'alice', 'missing', deadline=deadline())
        self.assert_code('not_found', self.store.save_turn, 'bob', self.request, self.response,
                         state=self.state, deadline=deadline())
        self.assert_code('not_found', self.store.find_turn, 'bob', self.request, deadline=deadline())

    def test_retry_same_input_returns_original_response(self):
        original = self.save()
        changed = replace(self.response, message='Новый ответ')
        self.assertEqual(self.save(response=changed), original)
        self.assertEqual(self.store.find_turn('alice', self.request, deadline=deadline()), original)
        self.assertEqual(len(self.store.history('alice', self.chat, deadline=deadline())), 1)
        self.assertEqual(self.store.load('alice', self.chat, deadline=deadline()).revision, 1)
        self.assert_code('conflict', self.save, request=replace(self.request, question='Другой вопрос'))

    def test_stale_revision_and_concurrent_writers(self):
        def run(n):
            try:
                turn = f'parallel-{n}'
                self.save(request=replace(self.request, turn_id=turn),
                          response=replace(self.response, trace=replace(self.response.trace, turn_id=turn)))
                return 'ok'
            except PortError as error:
                return error.code
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(list(pool.map(run, (1, 2))), ['ok', 'conflict'])
        self.assertEqual(len(self.store.history('alice', self.chat, deadline=deadline())), 1)
        self.assert_code('conflict', self.save)

    def test_failures_and_deadline(self):
        failure = FailureResponse('refused', 'unsupported_request', 'Отказ', self.response.trace)
        saved = self.save(response=failure)
        self.assertEqual(self.store.history('alice', self.chat, deadline=deadline())[0].response, saved)
        self.assert_code('deadline_exceeded', self.store.load, 'alice', self.chat, deadline=monotonic()-1)
        self.assert_code('deadline_exceeded', self.save, deadline=monotonic()-1)

    def test_transaction_rolls_back_and_corruption_is_reported(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TRIGGER reject_update BEFORE UPDATE ON chats BEGIN SELECT RAISE(ABORT,'test'); END")
        self.assert_code('history_unavailable', self.save)
        self.assertEqual(self.store.history('alice', self.chat, deadline=deadline()), ())
        self.assertEqual(self.store.load('alice', self.chat, deadline=deadline()).revision, 0)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('DROP TRIGGER reject_update')
            db.execute("UPDATE chats SET state='not JSON'")
        self.assert_code('history_unavailable', self.store.load, 'alice', self.chat, deadline=deadline())


if __name__ == '__main__':
    unittest.main()
