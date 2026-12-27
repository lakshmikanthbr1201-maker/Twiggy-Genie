"""Short, ownership-scoped transactions for Genie conversation state."""

from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import delete, func, select

from backend.models import GenieConversation
from backend.services import CommerceError


@dataclass
class Turn:
    id: UUID
    lease: UUID
    messages: list[dict]
    state: dict


def conversation_query(user_id: UUID):
    return select(GenieConversation).where(GenieConversation.user_id == user_id)


def missing_conversation():
    return CommerceError(404, "conversation_not_found", "Conversation not found.")


def claim_turn(factory, user_id: UUID, conversation_id: UUID | None) -> Turn:
    with factory.begin() as session:
        if conversation_id is None:
            row = GenieConversation(user_id=user_id)
            session.add(row)
            session.flush()
        else:
            query = conversation_query(user_id).where(GenieConversation.id == conversation_id).with_for_update()
            row = session.scalar(query)
            if row is None:
                raise missing_conversation()
        now = session.scalar(select(func.clock_timestamp()))
        if row.lease_until is not None and row.lease_until > now:
            raise CommerceError(409, "conversation_busy", "Another turn is in progress for this conversation.")
        row.lease_id = uuid4()
        row.lease_until = now + timedelta(seconds=120)
        return Turn(row.id, row.lease_id, row.messages, row.state)


def finish_turn(factory, user_id: UUID, turn: Turn, result: dict, user_message: str | None) -> None:
    with factory.begin() as session:
        query = conversation_query(user_id).where(
            GenieConversation.id == turn.id, GenieConversation.lease_id == turn.lease,
        ).with_for_update()
        row = session.scalar(query)
        if row is None:
            raise CommerceError(409, "conversation_busy", "The turn is no longer current.")
        messages = row.messages
        if user_message is not None:
            messages = [*messages, {"role": "user", "text": user_message}]
        row.messages = [*messages, {"role": "assistant", **result}]
        row.state = turn.state
        row.lease_id = None
        row.lease_until = None
        row.updated_at = session.scalar(select(func.clock_timestamp()))


def public_conversation(row: GenieConversation) -> dict:
    return {"conversation_id": row.id, "created_at": row.created_at, "updated_at": row.updated_at}


def list_conversations(factory, user_id: UUID, limit: int, offset: int) -> list[dict]:
    with factory() as session:
        query = conversation_query(user_id).order_by(
            GenieConversation.updated_at.desc(), GenieConversation.id.desc(),
        ).limit(limit).offset(offset)
        return [public_conversation(row) for row in session.scalars(query)]


def read_conversation(factory, user_id: UUID, conversation_id: UUID) -> dict:
    with factory() as session:
        row = session.scalar(conversation_query(user_id).where(GenieConversation.id == conversation_id))
        if row is None:
            raise missing_conversation()
        return {**public_conversation(row), "messages": row.messages, "pending_approval": row.state.get("approval")}


def clear_conversations(factory, user_id: UUID) -> None:
    with factory.begin() as session:
        rows = session.execute(conversation_query(user_id).with_only_columns(
            GenieConversation.id, GenieConversation.lease_until,
        ).order_by(GenieConversation.id).with_for_update()).all()
        now = session.scalar(select(func.clock_timestamp()))
        if any(row.lease_until is not None and row.lease_until > now for row in rows):
            raise CommerceError(409, "conversation_busy", "Wait for the active chat to finish before clearing history.")
        session.execute(delete(GenieConversation).where(
            GenieConversation.user_id == user_id, GenieConversation.id.in_([row.id for row in rows]),
        ))
