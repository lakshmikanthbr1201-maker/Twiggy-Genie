"""Authenticated JSON and SSE interfaces for the Genie conversation agent."""

import asyncio
from datetime import datetime
import json
import logging
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from backend.auth import BearerCredentials, CurrentUser
from backend.database import DatabaseSession
from backend.genie_agent import AgentError, Commerce, GenieTurn, run_approval, run_message, safe_text
from backend.genie_llm import ProviderError
from backend.genie_store import claim_turn, clear_conversations, finish_turn, list_conversations, read_conversation
from backend.order_lifecycle import TERMINAL_STATUSES, get_order_details
from backend.schemas import CartResponse, DishSearchResponse


router = APIRouter(prefix="/api/agent", tags=["Genie"])
logger = logging.getLogger("twiggy.genie")


def genie_user(user: CurrentUser, session: DatabaseSession) -> UUID:
    user_id = user.id
    # The provider and nested MCP/REST requests must not reserve an auth connection.
    session.close()
    return user_id


GenieUser = Annotated[UUID, Depends(genie_user)]


class MessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
    stream: bool = False


class ChatRequest(MessageRequest):
    conversation_id: UUID | None = None


class ApprovalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmation_id: UUID
    challenge_id: UUID
    decision: Literal["approve", "decline"]
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)] | None = None
    stream: bool = False


class PendingApproval(BaseModel):
    confirmation_id: UUID
    challenge_id: UUID
    stage: Literal[1, 2]
    expires_at: datetime
    requires_second: bool


class TurnResponse(BaseModel):
    conversation_id: UUID
    text: str
    code: str | None = None
    trace: list[dict]
    preview: dict | None = None
    order: dict | None = None
    dishes: list[DishSearchResponse] = Field(default_factory=list)
    has_more_dishes: bool = False
    profile_updated: bool = False
    cart: CartResponse | None = None
    pending_approval: PendingApproval | None = None


class ConversationSummary(BaseModel):
    conversation_id: UUID
    created_at: datetime
    updated_at: datetime


class ConversationDetail(ConversationSummary):
    messages: list[dict]
    pending_approval: PendingApproval | None = None


async def ignore_event(_event, _data):
    return None


async def execute_turn(factory, user_id, turn, commerce, *, message=None, provider=None, action=None, emit=ignore_event):
    agent = GenieTurn(turn.state, emit)
    agent.tool_timeout = commerce.mcp_timeout
    rendered_message = message
    if action is not None:
        default_text = "I approve this quote." if action.decision == "approve" else "I decline this quote."
        rendered_message = safe_text(action.message) if action.message else default_text
    try:
        async with asyncio.timeout(75):
            if action is None:
                result = await run_message(agent, turn, message, commerce, provider)
            else:
                result = await run_approval(agent, turn, action, commerce)
    except (AgentError, ProviderError) as exc:
        result = agent.result(str(exc), code=exc.code)
    except TimeoutError:
        result = agent.result("Genie's turn took too long. Check your cart before retrying.", code="turn_timeout")
    except asyncio.CancelledError:
        result = agent.result("The request was interrupted. Check your cart before retrying.", code="turn_interrupted")
        await asyncio.shield(run_in_threadpool(finish_turn, factory, user_id, turn, result, rendered_message))
        raise
    except Exception as exc:
        logger.error("Genie turn failed (%s)", type(exc).__name__)
        result = agent.result("Genie could not complete that request. Please try again.", code="genie_unavailable")
    await run_in_threadpool(finish_turn, factory, user_id, turn, result, rendered_message)
    return TurnResponse(conversation_id=turn.id, **result)


def event_line(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def stream_turn(factory, user_id, turn, commerce, message=None, provider=None, *, action=None):
    queue = asyncio.Queue()

    async def emit(event, data):
        queue.put_nowait((event, data))

    async def run():
        try:
            reply = await execute_turn(factory, user_id, turn, commerce, message=message, provider=provider, action=action, emit=emit)
            for index in range(0, len(reply.text), 80):
                await emit("delta", {"text": reply.text[index:index + 80]})
                await asyncio.sleep(0.02)
            await emit("message", reply.model_dump(mode="json"))
        except Exception:
            await emit("error", {"code": "genie_unavailable", "message": "Genie could not finish this turn."})
        finally:
            queue.put_nowait(None)

    worker = asyncio.create_task(run())
    tasks = commerce.request.app.state.genie_tasks
    tasks.add(worker)
    worker.add_done_callback(tasks.discard)
    async def events():
        try:
            yield event_line("conversation", {"conversation_id": str(turn.id), "message": message})
            while True:
                try:
                    async with asyncio.timeout(10):
                        item = await queue.get()
                except TimeoutError:
                    yield ": heartbeat\n\n"
                    continue
                if item is None:
                    break
                yield event_line(*item)
        finally:
            # The bounded turn finishes and saves its result after a disconnect.
            if worker.done():
                await worker

    return events()


async def submit_message(request, credentials, user_id, payload, conversation_id):
    factory = request.app.state.session_factory
    provider = request.app.state.genie_provider
    message = safe_text(payload.message)
    turn = await run_in_threadpool(claim_turn, factory, user_id, conversation_id)
    commerce = Commerce(request, credentials.credentials, user_id)
    if payload.stream:
        return StreamingResponse(
            stream_turn(factory, user_id, turn, commerce, message, provider), media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )
    return await execute_turn(factory, user_id, turn, commerce, message=message, provider=provider)


@router.post("/chat", response_model=TurnResponse)
async def chat(payload: ChatRequest, request: Request, user_id: GenieUser, credentials: BearerCredentials):
    return await submit_message(request, credentials, user_id, payload, payload.conversation_id)


@router.post("/conversations/{conversation_id}/messages", response_model=TurnResponse)
async def send_message(
    conversation_id: UUID, payload: MessageRequest, request: Request, user_id: GenieUser, credentials: BearerCredentials,
):
    return await submit_message(request, credentials, user_id, payload, conversation_id)


@router.post("/conversations/{conversation_id}/approval", response_model=TurnResponse)
async def decide(
    conversation_id: UUID, payload: ApprovalRequest, request: Request, user_id: GenieUser, credentials: BearerCredentials,
):
    factory = request.app.state.session_factory
    turn = await run_in_threadpool(claim_turn, factory, user_id, conversation_id)
    commerce = Commerce(request, credentials.credentials, user_id)
    if payload.stream:
        return StreamingResponse(stream_turn(factory, user_id, turn, commerce, action=payload), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
    return await execute_turn(factory, user_id, turn, commerce, action=payload)


def tracking_snapshot(factory, user_id, order_id):
    with factory() as session:
        return get_order_details(session, user_id, order_id).model_dump(mode="json", exclude={"cart_id"})


async def tracking_events(factory, user_id, order_id, snapshot, *, interval=2, ticks=12):
    yield event_line("order", snapshot)
    for _ in range(ticks):
        if snapshot["status"] in TERMINAL_STATUSES:
            return
        # Each next connection revalidates its JWT. No DB session is held while waiting.
        await asyncio.sleep(interval)
        current = await run_in_threadpool(tracking_snapshot, factory, user_id, order_id)
        if current != snapshot:
            snapshot = current
            yield event_line("order", snapshot)
        else:
            yield ": heartbeat\n\n"


@router.get("/orders/{order_id}/events")
async def track_events(order_id: UUID, request: Request, user_id: GenieUser):
    factory = request.app.state.session_factory
    initial = await run_in_threadpool(tracking_snapshot, factory, user_id, order_id)
    return StreamingResponse(tracking_events(factory, user_id, order_id, initial), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.get("/conversations", response_model=list[ConversationSummary])
def conversations(
    request: Request, user_id: GenieUser, limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=2_147_483_647)] = 0,
):
    return list_conversations(request.app.state.session_factory, user_id, limit, offset)


@router.get("/conversations/{conversation_id}", response_model=ConversationDetail)
def get_conversation(conversation_id: UUID, request: Request, user_id: GenieUser):
    return read_conversation(request.app.state.session_factory, user_id, conversation_id)


@router.delete("/conversations", status_code=204)
def delete_conversations(request: Request, user_id: GenieUser):
    clear_conversations(request.app.state.session_factory, user_id)
    return Response(status_code=204)
