"""Reputation use cases (``/rg``, ``/rb``) and rendering."""
from __future__ import annotations

import emoji

from timerbot.domain.ports import ProfileRepositoryPort


class ReputationService:
    """Awards and renders member reputation."""

    def __init__(self, profiles: ProfileRepositoryPort) -> None:
        self._profiles = profiles

    async def give(
        self,
        *,
        kind: str,
        chat_id: int,
        chat_type: str,
        target_id: int,
        target_name: str | None,
        giver_id: int,
        giver_name: str | None,
        alasan: str,
        tanggal: str,
        target_username: str | None = None,
    ) -> None:
        await self._profiles.add_reputation(
            kind=kind,
            tanggal=tanggal,
            chat_id=chat_id,
            chat_type=chat_type,
            user_id=target_id,
            user_name=target_name,
            alasan=alasan,
            user_id_from=giver_id,
            user_name_from=giver_name,
            username=target_username,
        )

    async def find_user(self, username: str) -> tuple[int, str | None] | None:
        """Resolve ``@username`` -> (user_id, display name) from stored rows."""
        return await self._profiles.find_user_by_username(username.lstrip("@"))

    async def global_summary(self, user_id: int) -> tuple[int, int, int]:
        """Cross-group reputation: (good, bad, groups)."""
        return await self._profiles.reputation_global(user_id)

    @staticmethod
    def tier(good: int, bad: int) -> str:
        """Certificate tier label from the net reputation (good - bad)."""
        net = good - bad
        if net >= 50:
            return "Legenda"
        if net >= 20:
            return "Master"
        if net >= 10:
            return "Ahli"
        if net >= 3:
            return "Terpelajar"
        if net >= 1:
            return "Anggota Baik"
        if net >= 0:
            return "Anggota Biasa"
        if net > -3:
            return "Kontroversial"
        return "Perusak"

    async def render(self, chat_id: int, user_id: int) -> str:
        """Render the ``reputasi`` block (stars / :shit:) for a member."""
        good, bad = await self._profiles.reputation_summary(chat_id, user_id)
        if good == 0 and bad == 0:
            return ""
        rep_g = ":star: x {}".format(good) if good > 10 else ":star:" * good
        rep_b = ":shit: x {}".format(bad) if bad > 10 else ":shit " * bad
        return emoji.emojize("reputasi\n{}\n{}".format(rep_g, rep_b))
