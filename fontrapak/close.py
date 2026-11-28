"""Two-phase close: every target page acknowledges `prepareClose` (edits drained, backend saved)
before any is destroyed.
One refusal resumes and keeps all. No engine or Qt; the window supplies `send`, `destroy` and
the waiting notice.
"""

import itertools

IDLE = "idle"
PREPARING = "preparing"
WAITING_FOR_USER = "waiting-for-user"
COMMITTING = "committing"

REASONS = {"tab", "project", "quit"}


class CloseCoordinator:
    def __init__(self, send, destroy):
        self.send = send  # (tab_id, message type, payload) -> None
        self.destroy = destroy  # (tab_id) -> None
        self.on_complete = lambda transaction, reason: None
        self.on_refused = lambda transaction, reason, error: None
        self.on_settled = lambda: None
        self.state = IDLE
        self.transaction = None
        self.reason = None
        self.targets = []
        self.pending = set()
        self._ids = itertools.count(1)

    def begin(self, tab_ids, reason):
        """Returns the transaction id, or None if a close is running or nothing needs closing."""
        assert reason in REASONS, reason
        if self.state != IDLE:
            return None
        targets = list(dict.fromkeys(tab_ids))
        if not targets and reason != "quit":
            return None
        transaction = f"close-{next(self._ids)}"
        self.transaction, self.reason = transaction, reason
        self.targets, self.pending = targets, set(targets)
        self.state = PREPARING
        if not targets:  # Quit on Home
            self._commit()
            return transaction
        for target in targets:
            self.send(target, "prepareClose", {"transaction": transaction})
        return transaction

    def reply(self, tab_id, transaction, ok, error=None):
        if (
            transaction != self.transaction
            or self.state not in (PREPARING, WAITING_FOR_USER)
            or tab_id not in self.pending
        ):
            return  # late, duplicate, or not a target
        if not ok:
            reason = self.reason
            self.cancel(transaction)
            self.on_refused(transaction, reason, error)
            return
        self.pending.remove(tab_id)
        if not self.pending:
            self._commit()

    def cancel(self, transaction):
        if transaction != self.transaction or self.state not in (
            PREPARING,
            WAITING_FOR_USER,
        ):
            return
        targets = self.targets
        self._reset()
        for target in targets:
            self.send(target, "resumeClose", {"transaction": transaction})

    # Shown by the window after a delay; replies still arrive while it is open.

    def wait_for_user(self, transaction):
        if transaction == self.transaction and self.state == PREPARING:
            self.state = WAITING_FOR_USER

    def keep_waiting(self, transaction):
        if transaction == self.transaction and self.state == WAITING_FOR_USER:
            self.state = PREPARING

    def force(self, transaction):
        """Force Exit: quit without the missing acknowledgments.
        Quits only; the user was warned."""
        if (
            transaction == self.transaction
            and self.reason == "quit"
            and self.state in (PREPARING, WAITING_FOR_USER)
        ):
            self._commit()

    def _commit(self):
        transaction, reason, targets = self.transaction, self.reason, self.targets
        self.state = COMMITTING
        for target in targets:
            self.send(target, "commitClose", {"transaction": transaction})
        for target in targets:
            self.destroy(target)
        self._reset()
        self.on_complete(transaction, reason)

    def _reset(self):
        self.state = IDLE
        self.transaction = self.reason = None
        self.targets, self.pending = [], set()
        self.on_settled()
