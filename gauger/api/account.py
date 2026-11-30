"""Account endpoints: signIn, register, recovery, password, deletion, codes."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

import httpx
from tenacity import (
    AsyncRetrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from ..config import TENANT_CODE
from ..models import (
    ChangePasswordResult,
    DeleteResult,
    RecoverUsernameResult,
    RegisterResult,
    SignInResponse,
    UsernameAvailableResult,
)


def _created_on() -> str:
    """The app sends a locale timestamp; ISO-8601 serves the same purpose."""
    return datetime.now().isoformat(timespec="seconds")


class AccountAPI:
    """Endpoints on the consumer host (see GREMLIN_API.md §5)."""

    async def _sign_in_raw(self, username: str, password: str) -> SignInResponse:
        data = await self._consumer_json(
            "POST", "/consumer/signIn", json_body={"username": username, "password": password}
        )
        return SignInResponse.model_validate(data)

    async def sign_in(self, username: str, password: str) -> SignInResponse:
        """POST /consumer/signIn → token + user; stores the token for reuse."""
        resp = await self._sign_in_raw(username, password)
        await self._apply_session(resp, username)
        self._credentials = (username, password)  # in-memory only; enables 401 re-login
        return resp

    async def login(self, username: str, password: str, max_attempts: int = 5) -> SignInResponse:
        """App-style login: sign-in + /tms/config, retrying transport errors.

        Mirrors the app's ×5 retry (module 1510). Authentication failures are
        never retried, and the backoff sleeps asynchronously.
        """
        async for attempt in AsyncRetrying(
            stop=stop_after_attempt(max_attempts),
            wait=wait_exponential(multiplier=0.5, max=8),
            retry=retry_if_exception_type(httpx.TransportError),
            reraise=True,
        ):
            async with attempt:
                resp = await self.sign_in(username, password)
                await self.get_tms_config()
                return resp
        raise AssertionError("unreachable")  # pragma: no cover

    def use_token(
        self,
        token: str,
        subscriber_id: Optional[object] = None,
        dealer_id: Optional[object] = None,
        username: Optional[str] = None,
    ) -> None:
        """Skip sign-in and use a token captured earlier (transient, not persisted)."""
        self.token_store.set(token, username=username, persist=False)
        self.username = username
        self.subscriber_id = subscriber_id
        self.dealer_id = dealer_id

    async def get_username_available(self, username: str) -> bool:
        data = await self._consumer_json("GET", f"/consumer/usernameAvailable/{username}")
        return UsernameAvailableResult.model_validate(data).is_available

    async def register(
        self,
        *,
        username: str,
        email: str,
        password: str,
        confirm_password: str,
        account_number: str,
        phone_number: str,
        serial_number: str,
    ) -> RegisterResult:
        body = {
            "username": username,
            "email": email,
            "password": password,
            "confirmPassword": confirm_password,
            "accountNumber": account_number,
            "phoneNumber": phone_number,
            "serialNumber": serial_number,
        }
        return RegisterResult.model_validate(
            await self._consumer_json("POST", "/consumer/register", json_body=body)
        )

    async def recover_username(self, email: str, serial_number: str) -> RecoverUsernameResult:
        body = {"email": email, "serialNumber": serial_number}
        return RecoverUsernameResult.model_validate(
            await self._consumer_json("POST", "/consumer/recoverUsername", json_body=body)
        )

    async def change_password(
        self, username: str, new_password: str, confirm_new_password: str
    ) -> ChangePasswordResult:
        """POST /consumer/changePassword — no token needed; carries the app's tenant code."""
        body = {
            "username": username,
            "newPassword": new_password,
            "confirmNewPassword": confirm_new_password,
            "code": TENANT_CODE,
        }
        return ChangePasswordResult.model_validate(
            await self._consumer_json("POST", "/consumer/changePassword", json_body=body)
        )

    async def change_password_consumer(
        self, old_password: str, new_password: str, reenter_password: str
    ) -> ChangePasswordResult:
        """POST /consumer/changePasswordConsumer — authenticated variant (app module 1507)."""
        body = {
            "oldPassword": old_password,
            "newPassword": new_password,
            "reenterPassword": reenter_password,
            "code": TENANT_CODE,
        }
        return ChangePasswordResult.model_validate(
            await self._consumer_json("POST", "/consumer/changePasswordConsumer", json_body=body)
        )

    async def delete_account(self, username: str) -> DeleteResult:
        return DeleteResult.model_validate(
            await self._consumer_json(
                "POST", "/consumer/delete", json_body={"username": username}
            )
        )

    # -- v5.9.5 replacements for the retired alert service (GREMLIN_API.md §8.3) --

    async def send_verification_code(self, username: str) -> object:
        """POST /consumer/recoverUsername/sendcode {username, createdOn}."""
        return await self._consumer_json(
            "POST",
            "/consumer/recoverUsername/sendcode",
            json_body={"username": username, "createdOn": _created_on()},
        )

    async def check_verification_code(self, email: str, code: str) -> object:
        """POST /consumer/recoverUsername/checkcode {email, code, createdOn}."""
        return await self._consumer_json(
            "POST",
            "/consumer/recoverUsername/checkcode",
            json_body={"email": email, "code": code, "createdOn": _created_on()},
        )
