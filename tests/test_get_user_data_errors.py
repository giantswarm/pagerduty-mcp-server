"""get_user_data failures, from the HTTP transport up to the MCP client."""

import json
import unittest
from unittest.mock import patch

import httpx2
from mcp import Client
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import TextContent

from pagerduty_mcp.context.application_context_strategy import PagerdutyMCPClient
from pagerduty_mcp.server import add_read_only_tool
from pagerduty_mcp.tools.users import get_user_data

FAKE_API_KEY = "fake-key-wxyz"
NO_USER_HINT = "general access (account-level) key"
# The wording in the test fixture of the pagerduty library.
ACCOUNT_KEY_ERROR = (
    "Because this request was made using an account-level access token, we were unable to determine the "
    "user's identity. Please use a user-level token."
)
USER = {"name": "John Doe", "email": "john.doe@example.com", "role": "user", "teams": []}


def answer(status: int, body: object = b""):
    """Fake a PagerDuty answer with a streamed body, as a real transport returns it."""
    content = body if isinstance(body, bytes) else json.dumps(body).encode()
    return httpx2.Response(status, stream=httpx2.ByteStream(content))


class TestGetUserDataErrors(unittest.IsolatedAsyncioTestCase):
    async def call_tool(self, handler):
        """Call get_user_data through an MCP server, with PagerDuty's HTTP answers faked by handler."""
        client = PagerdutyMCPClient(FAKE_API_KEY)
        client.sleep_timer = 0
        mcp = MCPServer("test")
        add_read_only_tool(mcp, get_user_data)
        with (
            patch("pagerduty_mcp.tools.users.get_client", return_value=client),
            patch.object(client, "_transport_for_url", return_value=httpx2.MockTransport(handler)),
        ):
            async with Client(mcp) as mcp_client:
                result = await mcp_client.call_tool("get_user_data", {})
        content = result.content[0]
        assert isinstance(content, TextContent)
        self.assertNotIn(FAKE_API_KEY[-4:], content.text)
        return result.is_error, content.text

    async def error_text(self, status: int, body: object = b""):
        is_error, text = await self.call_tool(lambda request: answer(status, body))
        self.assertTrue(is_error)
        return text

    async def test_success(self):
        is_error, text = await self.call_tool(lambda request: answer(200, {"user": USER}))

        self.assertFalse(is_error)
        self.assertIn(USER["email"], text)

    async def test_account_level_key(self):
        text = await self.error_text(400, {"error": ACCOUNT_KEY_ERROR})

        self.assertIn(f"HTTP 400: {ACCOUNT_KEY_ERROR}", text)
        self.assertIn(NO_USER_HINT, text)

    async def test_error_object(self):
        body = {"error": {"message": "Invalid Input Provided", "code": 2001, "errors": ["No user.", 7]}}

        text = await self.error_text(400, body)

        self.assertIn("HTTP 400: Invalid Input Provided; No user.; 7", text)

    async def test_odd_bodies(self):
        cases = [
            ({"error": {"message": "Denied", "errors": None}}, "Denied"),
            ({"error": {"message": None, "errors": "Only this"}}, "Only this"),
            (["Denied"], "Forbidden (no PagerDuty error message)"),
            ({"error": ["Denied"]}, "Forbidden (no PagerDuty error message)"),
            ("Denied", "Forbidden (no PagerDuty error message)"),
            (None, "Forbidden (no PagerDuty error message)"),
            (b"<html>down</html>", "Forbidden (no PagerDuty error message)"),
            ({"error": "x" * 900}, "x" * 500),
        ]
        for body, detail in cases:
            with self.subTest(body=body):
                text = await self.error_text(403, body)

                self.assertTrue(text.endswith(f"HTTP 403: {detail}"), text)

    async def test_other_statuses_have_no_hint(self):
        for status in (401, 403, 404, 503):
            with self.subTest(status=status):
                text = await self.error_text(status)

                self.assertIn(f"HTTP {status}: ", text)
                self.assertNotIn(NO_USER_HINT, text)

    async def test_success_status_without_user(self):
        for body in (b"", b"<html></html>", {"users": []}):
            with self.subTest(body=body):
                text = await self.error_text(200, body)

                self.assertIn("HTTP 200, but the response holds no user.", text)

    async def test_invalid_user_names_fields_only(self):
        user = {**USER, "name": None, "role": ["secret-value"]}

        text = await self.error_text(200, {"user": user})

        self.assertIn("PagerDuty returned a user with invalid fields: name, role", text)
        self.assertNotIn("secret-value", text)
        self.assertIn("invalid fields: user", await self.error_text(200, {"user": None}))

    async def test_network_error(self):
        def refuse(request):
            raise httpx2.ConnectError("connection refused", request=request)

        is_error, text = await self.call_tool(refuse)

        self.assertTrue(is_error)
        self.assertIn("No response from PagerDuty for GET /users/me (ConnectError).", text)
        self.assertNotIn(NO_USER_HINT, text)

    def test_raises_tool_error(self):
        """Only a ToolError's text survives mcp 2.1 and later; older versions pass on any exception's."""
        client = PagerdutyMCPClient(FAKE_API_KEY)
        transport = httpx2.MockTransport(lambda request: answer(403))

        with (
            patch("pagerduty_mcp.tools.users.get_client", return_value=client),
            patch.object(client, "_transport_for_url", return_value=transport),
            self.assertRaises(ToolError),
        ):
            get_user_data()


if __name__ == "__main__":
    unittest.main()
