"""A caller of the CRM's HTTP API: a signed-in browser, the voice worker, or WhatsApp."""

from uuid import uuid4

import httpx

from .core import NotYetBuilt, RouteMissing, UnexpectedResponse

BASE_URL = "https://crm.test"
WEB_ORIGIN = BASE_URL

# What FastAPI answers for a path or method that has no route, as opposed to the API's own
# NOT_FOUND for a record that does not exist.
_NO_ROUTE = {404: {"detail": "Not Found"}, 405: {"detail": "Method Not Allowed"}}
_WRITES = {"POST", "PUT", "PATCH", "DELETE"}


class Api:
    def __init__(
        self,
        app,
        *,
        origin: str | None = WEB_ORIGIN,
        idempotency: bool = True,
        headers: dict[str, str] | None = None,
    ):
        """`origin` and `idempotency` are what a browser sends; the worker and WhatsApp send
        neither."""
        base = {"origin": origin} if origin else {}
        self.idempotency = idempotency
        self.http = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url=BASE_URL,
            headers={**base, **(headers or {})},
        )

    async def aclose(self) -> None:
        await self.http.aclose()

    async def request(self, method: str, path: str, **options) -> httpx.Response:
        headers = dict(options.pop("headers", None) or {})
        if self.idempotency and method in _WRITES:
            headers.setdefault("idempotency-key", str(uuid4()))
        return await self.http.request(method, path, headers=headers, **options)

    async def call(self, method: str, path: str, **options) -> object:
        """The response body of a request that must succeed."""
        response = await self.request(method, path, **options)
        body = _body(response)
        if _NO_ROUTE.get(response.status_code) == body:
            raise RouteMissing(method, path)
        if not response.is_success:
            raise UnexpectedResponse(method, path, response.status_code, body)
        return body

    async def refused(self, method: str, path: str, code: str, **options) -> dict:
        """The error body of a request that must be refused with `code`."""
        response = await self.request(method, path, **options)
        body = _body(response)
        if _NO_ROUTE.get(response.status_code) == body:
            raise RouteMissing(method, path)
        if response.is_success:
            raise NotYetBuilt(f"{method} {path} to be refused with {code}, but it succeeded")
        if not isinstance(body, dict) or body.get("code") != code:
            raise UnexpectedResponse(method, path, response.status_code, body)
        return body

    async def get(self, path: str, **options) -> object:
        return await self.call("GET", path, **options)

    async def post(self, path: str, **options) -> object:
        return await self.call("POST", path, **options)

    async def put(self, path: str, **options) -> object:
        return await self.call("PUT", path, **options)

    async def patch(self, path: str, **options) -> object:
        return await self.call("PATCH", path, **options)

    async def delete(self, path: str, **options) -> object:
        return await self.call("DELETE", path, **options)


async def sign_in(app, email: str, password: str) -> Api:
    api = Api(app)
    try:
        await api.post("/v1/auth/login", json={"email": email, "password": password})
    except BaseException:
        await api.aclose()
        raise
    return api


def _body(response: httpx.Response) -> object:
    if not response.content:
        return {}
    if "json" in response.headers.get("content-type", ""):
        return response.json()
    return response.text
