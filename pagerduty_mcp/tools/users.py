from mcp.server.mcpserver.exceptions import ToolError
from pagerduty import Error as PagerDutyError
from pydantic import ValidationError

from pagerduty_mcp.client import get_client
from pagerduty_mcp.models import ListResponseModel, User, UserQuery


def _users_me_error(error: PagerDutyError) -> str:
    """Describe a failed GET /users/me without the client's own message.

    That message can contain part of the API key, so only the status and PagerDuty's error fields are used.
    """
    response = error.response
    if response is None:
        cause = type(error.__cause__ or error).__name__
        return f"No response from PagerDuty for GET /users/me ({cause})."

    if response.is_success:
        return f"PagerDuty answered GET /users/me with HTTP {response.status_code}, but the response holds no user."

    try:
        body = response.json()
    except ValueError:
        body = None
    # PagerDuty sends "error" as an object, or as a plain string for an account-level key.
    reported = body.get("error") if isinstance(body, dict) else None
    if isinstance(reported, dict):
        errors = reported.get("errors")
        parts = [reported.get("message"), *(errors if isinstance(errors, list) else [errors])]
        reported = "; ".join(str(part) for part in parts if part)
    elif not isinstance(reported, str):
        reported = None
    detail = reported[:500] if reported else f"{response.reason_phrase} (no PagerDuty error message)"
    message = f"PagerDuty answered GET /users/me with HTTP {response.status_code}: {detail}"

    # The API reference lists only 400 (and the 429 rate limit) as errors of GET /users/me.
    if response.status_code == 400:
        message += (
            "\n/users/me needs a user-level API key or an OAuth token. "
            "If this server uses a general access (account-level) key, there is no current user to return."
        )
    return message


def get_user_data() -> User:
    """Get the current user's data.

    Returns:
        User: User name, role, id, and summary and teams
    """
    try:
        response = get_client().rget("/users/me")
    except PagerDutyError as error:
        # mcp 2.0 passes the text of any exception on to the client, 2.1 and later only a ToolError's.
        raise ToolError(_users_me_error(error)) from error
    try:
        return User.model_validate(response)
    except ValidationError as error:
        # Field names only: the values are the user's personal data.
        fields = sorted({".".join(map(str, item["loc"])) or "user" for item in error.errors()})
        raise ToolError(f"PagerDuty returned a user with invalid fields: {', '.join(fields)[:500]}") from error


def list_users(query_model: UserQuery | None = None) -> ListResponseModel[User]:
    """List users, optionally filtering by name (query) and team IDs.

    Args:
        query_model: Optional filtering parameters

    Returns:
        List of users matching the criteria.
    """
    if query_model is None:
        query_model = UserQuery()
    response = get_client().rget("/users", params=query_model.to_params())
    users = [User(**user) for user in response]
    return ListResponseModel[User](response=users)
