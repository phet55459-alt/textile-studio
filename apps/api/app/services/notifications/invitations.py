"""Development-safe invitation delivery adapter (no real SMTP/SMS credentials required)."""

from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class DispatchedInvitation:
    """Recorded invitation dispatch event for dev/test verification."""

    recipient_email: str
    organization_name: str
    role_name: str
    raw_token: str


class InvitationNotifierProtocol(Protocol):
    """Abstraction for outbound workspace invitation notifications."""

    delivery_channel: str

    def send_invitation(
        self,
        *,
        recipient_email: str,
        organization_name: str,
        role_name: str,
        raw_token: str,
    ) -> None:
        """Deliver an invitation notification without logging secret tokens."""


@dataclass
class DevSafeInvitationNotifier:
    """In-memory development adapter that avoids external SMTP/SMS dependencies."""

    delivery_channel: str = "dev_outbox"
    sent: list[DispatchedInvitation] = field(default_factory=list)

    def send_invitation(
        self,
        *,
        recipient_email: str,
        organization_name: str,
        role_name: str,
        raw_token: str,
    ) -> None:
        self.sent.append(
            DispatchedInvitation(
                recipient_email=recipient_email,
                organization_name=organization_name,
                role_name=role_name,
                raw_token=raw_token,
            )
        )


_default_notifier = DevSafeInvitationNotifier()


def get_invitation_notifier() -> DevSafeInvitationNotifier:
    """Return the active invitation notifier instance."""
    return _default_notifier
