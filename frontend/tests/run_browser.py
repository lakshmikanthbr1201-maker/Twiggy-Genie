"""Run Chromium against the built frontend and real API/MCP in disposable PostgreSQL."""

import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
from secrets import token_urlsafe
import socket
import subprocess
from threading import Thread
from time import monotonic, sleep

from pydantic import SecretStr
import uvicorn

from backend.config import AuthSettings, PROJECT_ROOT
from backend.genie_llm import ModelReply, ProviderError, ToolCall
from backend.main import create_app
from evaluation.isolation import evaluation_settings, isolated_catalog


class BrowserPlanner:
    async def complete(self, messages, _tools):
        prompt = next(row["content"] for row in reversed(messages) if row["role"] == "user")
        if prompt == "Find restaurants in Bengaluru and compare their ratings.":
            if messages[-1]["role"] == "tool":
                return ModelReply("Here are matching restaurants.")
            await asyncio.sleep(0.3)
            return ModelReply(calls=(ToolCall("search", "search_restaurants", '{"city":"Bengaluru","limit":2}'),))
        if prompt == "Which city did I ask for?":
            previous = any(row["role"] == "user" and "Find restaurants in Bengaluru" in row["content"] for row in messages)
            return ModelReply("You asked for Bengaluru." if previous else "Which city did you mean?")
        if prompt == "Show the menu during a provider outage.":
            raise ProviderError("provider_unavailable", "Genie's model is temporarily unavailable.")
        if prompt == "Show the menu during provider throttling.":
            raise ProviderError("provider_rate_limited", "Genie is busy right now. Please wait a moment before trying again.")
        if prompt == "Add 6 D0001 from R001":
            return ModelReply(calls=(ToolCall("add", "add_to_cart", json.dumps({
                "dish_id": "D0001", "restaurant_id": "R001", "quantity": 6,
            })),))
        if messages[-1]["role"] == "tool":
            return ModelReply("Here are matching dishes.")
        return ModelReply(calls=(ToolCall("menu", "get_menu", '{"restaurant_id":"R019"}'),))


def main():
    frontend = PROJECT_ROOT / "frontend"
    if not (frontend / "dist" / "index.html").is_file():
        raise SystemExit("Build the frontend before running the browser test.")
    settings, url = evaluation_settings()
    with isolated_catalog(url, settings.seed_data_dir) as engine, socket.socket() as listener:
        app = create_app(engine, auth_settings=AuthSettings(jwt_secret=SecretStr(token_urlsafe(48))))
        original = app.router.lifespan_context

        @asynccontextmanager
        async def lifespan(application):
            async with original(application):
                application.state.genie_provider = BrowserPlanner()
                application.state.genie_settings.genie_mcp_url = None
                yield

        app.router.lifespan_context = lifespan
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        config = uvicorn.Config(app, log_level="error", access_log=False)
        server = uvicorn.Server(config)
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = monotonic() + 15
            while thread.is_alive() and not server.started and monotonic() < deadline:
                sleep(0.05)
            if not server.started:
                raise RuntimeError("The browser test API did not start.")
            env = {**os.environ, "TWIGGY_WEB_ORIGIN": f"http://127.0.0.1:{port}"}
            node = os.environ.get("NODE_BINARY", "node")
            subprocess.run([node, str(Path("tests") / "browser.mjs")], cwd=frontend, env=env, check=True)
        finally:
            server.should_exit = True
            thread.join(15)


if __name__ == "__main__":
    main()
