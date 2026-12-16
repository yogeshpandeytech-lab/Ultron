# import hashlib
# from dataclasses import dataclass
# from typing import Any

# import httpx

# from app.config import settings
# from app.core.exceptions import ProviderError
# from app.repository.redisForGeminiChacheStore import RedisGeminiCacheStore
# import logging


# # ==========================================================
# # Return Model
# # ==========================================================
# logger = logging.getLogger(__name__)
# @dataclass(slots=True)
# class PreparedGeminiRequest:
#     cache_id: str
#     system_prompt: str
#     messages: list[dict[str, Any]]


# # ==========================================================
# # Gemini Cache Manager
# # ==========================================================

# class GeminiCacheManager:
#     def __init__(self):
#         self.MODEL = settings.GEMINI_MODEL   # __init__ me move karo
#         self.TTL = f"{settings.GEMINI_CACHE_TTL_SECONDS}s"
#         self.redis = RedisGeminiCacheStore()
#         self.gemini_api_key = settings.GEMINI_API_KEY
#         self.base_url = "https://generativelanguage.googleapis.com/v1beta/models"
#     @property
#     def cache_url(self) -> str:
#         return (
#             f"{self.base_url}/cachedContents"
#             f"?key={self.gemini_api_key}"
#         )

#     # ------------------------------------------------------

#     @staticmethod
#     def _hash(text: str) -> str:
#         return hashlib.sha256(
#             text.encode("utf-8")
#         ).hexdigest()

#     # ------------------------------------------------------

#     @staticmethod
#     def split_messages(
#         messages: list[dict[str, Any]],
#     ) -> tuple[str, list[dict[str, Any]]]:

#         if not messages:
#             raise ValueError("Messages cannot be empty.")

#         system_prompt: str | None = None
#         remaining: list[dict[str, Any]] = []

#         for message in messages:

#             role = message.get("role")
#             content = message.get("content")

#             if role is None:
#                 raise ValueError("Message role is missing.")

#             if content is None:
#                 raise ValueError("Message content is missing.")

#             if role == "system" and system_prompt is None:
#                 system_prompt = content
#                 continue

#             remaining.append(message)

#         if system_prompt is None:
#             raise ValueError("System prompt not found.")

#         return system_prompt, remaining

#     # ------------------------------------------------------

#     async def get_cache_from_redis(
#         self,
#         cache_hash: str,
#     ) -> str | None:

#         return await self.redis.get(cache_hash)

#     # ------------------------------------------------------

#     async def save_cache_to_redis(
#         self,
#         cache_hash: str,
#         cache_id: str,
#     ) -> None:

#         await self.redis.save(
#             cache_hash,
#             cache_id,
#         )

#     # ------------------------------------------------------

#     async def create_cache(
#         self,
#         system_prompt: str,
#     ) -> str:

#         payload = {
#             "model": self.MODEL,
#             "displayName": "system-cache",
#             "ttl": self.TTL,
#             "systemInstruction": {
#                 "parts": [
#                     {
#                         "text": system_prompt,
#                     }
#                 ]
#             },
#         }

#         try:

#             async with httpx.AsyncClient(timeout=60) as client:

#                 response = await client.post(
#                     self.cache_url,
#                     json=payload,
#                 )

#             response.raise_for_status()

#         except httpx.TimeoutException as e:

#             raise ProviderError(
#                 f"Gemini cache creation timed out: {e}"
#             ) from e

#         except httpx.HTTPStatusError as e:

#             message = e.response.text

#             try:
#                 error = e.response.json()

#                 message = (
#                     error.get("error", {})
#                     .get("message", message)
#                 )

#             except Exception:
#                 pass

#             raise ProviderError(
#                 f"Gemini cache creation failed: {message}"
#             ) from e

#         except httpx.RequestError as e:

#             raise ProviderError(
#                 f"Gemini cache request failed: {e}"
#             ) from e

#         try:

#             data = response.json()

#         except ValueError as e:

#             raise ProviderError(
#                 "Gemini returned invalid JSON while creating cache."
#             ) from e

#         cache_name = data.get("name")

#         if not isinstance(cache_name, str) or not cache_name:

#             raise ProviderError(
#                 "Gemini did not return a valid cache id."
#             )

#         return cache_name

#     # ------------------------------------------------------

#     async def prepare_request(
#         self,
#         messages: list[dict[str, Any]],
#     ) -> PreparedGeminiRequest:

#         try:

#             system_prompt, remaining = (
#                 self.split_messages(messages)
#             )
#             print("system_prompt",system_prompt)
#             print('remaining',remaining)

#         except ValueError as e:

#             raise ProviderError(str(e)) from e

#         cache_hash = self._hash(system_prompt)

#         cache_id = await self.get_cache_from_redis(
#             cache_hash,
#         )

#         if cache_id is None:

#             cache_id = await self.create_cache(
#                 system_prompt,
#             )

#             await self.save_cache_to_redis(
#                 cache_hash,
#                 cache_id,
#             )

#         return PreparedGeminiRequest(
#             cache_id=cache_id,
#             system_prompt=system_prompt,
#             messages=remaining,
#         )

import hashlib
import logging
from dataclasses import dataclass
from typing import Any

import httpx

from app.config import settings
from app.core.exceptions  import ProviderError
from app.repository.redisForGeminiChacheStore import RedisGeminiCacheStore

# Initialize the logger for this module
logger = logging.getLogger(__name__)

# ==========================================================
# Return Model
# ==========================================================

@dataclass(slots=True)
class PreparedGeminiRequest:
    cache_id: str | None
    system_prompt: str
    messages: list[dict[str, Any]]


# ==========================================================
# Gemini Cache Manager
# ==========================================================

class GeminiCacheManager:
    # Minimum context size accepted by Gemini explicit caching for this model.
    # Keep this next to the cache implementation rather than making it a setting.
    MIN_EXPLICIT_CACHE_TOKENS = 32768

    def __init__(self):
        self.MODEL = settings.GEMINI_MODEL
        self.TTL = f"{settings.GEMINI_CACHE_TTL_SECONDS}s"
        self.redis = RedisGeminiCacheStore()
        self.gemini_api_key = settings.GEMINI_API_KEY
        self.base_url = "https://generativelanguage.googleapis.com/v1beta/models"
        logger.debug(f"Initialized GeminiCacheManager with model: {self.MODEL} and TTL: {self.TTL}")

    @property
    def cache_url(self) -> str:
        return (
            f"{self.base_url}/cachedContents"
            f"?key={self.gemini_api_key}"
        )

    @property
    def count_tokens_url(self) -> str:
        return (
            f"{self.base_url}/{self.MODEL}:countTokens"
            f"?key={self.gemini_api_key}"
        )

    # ------------------------------------------------------

    @staticmethod
    def _hash(text: str) -> str:
        hashed_text = hashlib.sha256(text.encode("utf-8")).hexdigest()
        logger.debug(f"Generated hash for text: {hashed_text}")
        return hashed_text

    # ------------------------------------------------------

    @staticmethod
    def split_messages(
        messages: list[dict[str, Any]],
    ) -> tuple[str, list[dict[str, Any]]]:
        logger.debug(f"Splitting {len(messages) if messages else 0} messages.")

        if not messages:
            logger.error("Failed to split messages: Messages list is empty.")
            raise ValueError("Messages cannot be empty.")

        system_prompt: str | None = None
        remaining: list[dict[str, Any]] = []

        for message in messages:
            role = message.get("role")
            content = message.get("content")

            if role is None:
                logger.error("Failed to split messages: Message role is missing.", extra={"message": message})
                raise ValueError("Message role is missing.")

            if content is None:
                logger.error("Failed to split messages: Message content is missing.", extra={"message": message})
                raise ValueError("Message content is missing.")

            if role == "system" and system_prompt is None:
                system_prompt = content
                continue

            remaining.append(message)

        if system_prompt is None:
            logger.error("Failed to split messages: System prompt not found.")
            raise ValueError("System prompt not found.")

        logger.debug(f"Successfully extracted system prompt and {len(remaining)} remaining messages.")
        return system_prompt, remaining

    # ------------------------------------------------------

    async def get_cache_from_redis(
        self,
        cache_hash: str,
    ) -> str | None:
        logger.debug(f"Fetching cache ID from Redis for hash: {cache_hash}")
        cache_id = await self.redis.get(cache_hash)
        
        if cache_id:
            logger.info(f"Cache HIT in Redis for hash: {cache_hash} -> {cache_id}")
        else:
            logger.info(f"Cache MISS in Redis for hash: {cache_hash}")
            
        return cache_id

    # ------------------------------------------------------

    async def save_cache_to_redis(
        self,
        cache_hash: str,
        cache_id: str,
    ) -> None:
        logger.debug(f"Saving cache ID to Redis. Hash: {cache_hash}, Cache ID: {cache_id}")
        await self.redis.save(
            cache_hash,
            cache_id,
        )
        logger.info(f"Successfully saved cache ID '{cache_id}' to Redis.")

    # ------------------------------------------------------

    async def create_cache(
        self,
        system_prompt: str,
    ) -> str:
        logger.info("Initiating request to create a new Gemini system-cache.")
        
        payload = {
            "model": self.MODEL,
            "displayName": "system-cache",
            "ttl": self.TTL,
            "systemInstruction": {
                "parts": [
                    {
                        "text": system_prompt,
                    }
                ]
            },
        }

        try:
            async with httpx.AsyncClient(timeout=60) as client:
                logger.debug("Sending POST request to Gemini cachedContents endpoint.")
                response = await client.post(
                    self.cache_url,
                    json=payload,
                )
            response.raise_for_status()

        except httpx.TimeoutException as e:
            logger.error(f"Gemini cache creation timed out: {e}")
            raise ProviderError(f"Gemini cache creation timed out: {e}") from e

        except httpx.HTTPStatusError as e:
            message = e.response.text
            try:
                error = e.response.json()
                message = error.get("error", {}).get("message", message)
            except Exception:
                pass
            
            logger.error(f"HTTP Error during Gemini cache creation: {message}")
            raise ProviderError(f"Gemini cache creation failed: {message}") from e

        except httpx.RequestError as e:
            logger.error(f"Network error during Gemini cache request: {e}")
            raise ProviderError(f"Gemini cache request failed: {e}") from e

        try:
            data = response.json()
        except ValueError as e:
            logger.error("Invalid JSON response from Gemini API while creating cache.")
            raise ProviderError("Gemini returned invalid JSON while creating cache.") from e

        cache_name = data.get("name")

        if not isinstance(cache_name, str) or not cache_name:
            logger.error(f"Gemini returned an invalid cache id. Response payload: {data}")
            raise ProviderError("Gemini did not return a valid cache id.")

        logger.info(f"Successfully created Gemini cache with ID: {cache_name}")
        return cache_name

    # ------------------------------------------------------

    async def count_system_prompt_tokens(self, system_prompt: str) -> int:
        """Return Gemini's exact token count for the reusable system prompt."""
        payload = {
            "contents": [
                {
                    "role": "user",
                    "parts": [{"text": system_prompt}],
                }
            ]
        }

        try:
            async with httpx.AsyncClient(timeout=60) as client:
                response = await client.post(self.count_tokens_url, json=payload)
            response.raise_for_status()
            data = response.json()
            print("the response from count",data)
        except httpx.TimeoutException as e:
            raise ProviderError(f"Gemini token count timed out: {e}") from e
        except httpx.HTTPStatusError as e:
            raise ProviderError(
                f"Gemini token count failed: {e.response.text}"
            ) from e
        except httpx.RequestError as e:
            raise ProviderError(f"Gemini token count request failed: {e}") from e
        except ValueError as e:
            raise ProviderError("Gemini returned invalid JSON while counting tokens.") from e

        token_count = data.get("totalTokens")
        if not isinstance(token_count, int):
            raise ProviderError("Gemini did not return a valid system prompt token count.")

        logger.info("Gemini system prompt token count: %s", token_count)
        return token_count

    # ------------------------------------------------------

    async def get_system_prompt_token_count(
        self,
        cache_hash: str,
        system_prompt: str,
    ) -> int:
        token_count = await self.redis.get_token_count(cache_hash)
        if token_count is not None:
            logger.info("Gemini system prompt token-count cache HIT: %s", token_count)
            return token_count

        logger.info("Gemini system prompt token-count cache MISS; calling Gemini countTokens.")
        token_count = await self.count_system_prompt_tokens(system_prompt)
        await self.redis.save_token_count(cache_hash, token_count)
        logger.info("Saved Gemini system prompt token count to Redis: %s", token_count)
        return token_count

    # ------------------------------------------------------

    async def prepare_request(
        self,
        messages: list[dict[str, Any]],
    ) -> PreparedGeminiRequest:
        logger.info("Preparing Gemini request and evaluating cache.")

        try:
            system_prompt, remaining = self.split_messages(messages)
            logger.debug(f"System prompt length: {len(system_prompt)} characters.")
            logger.debug(f"Remaining messages count: {len(remaining)}.")
        except ValueError as e:
            logger.error(f"Request preparation failed during message splitting: {e}")
            raise ProviderError(str(e)) from e

        cache_hash = self._hash(system_prompt)
        token_count = await self.get_system_prompt_token_count(
            cache_hash,
            system_prompt,
        )
        if token_count < self.MIN_EXPLICIT_CACHE_TOKENS:
            logger.info(
                "Skipping Gemini explicit cache: system prompt has %s tokens; "
                "%s are required.",
                token_count,
                self.MIN_EXPLICIT_CACHE_TOKENS,
            )
            return PreparedGeminiRequest(
                cache_id=None,
                system_prompt=system_prompt,
                messages=messages,
            )

        cache_id = await self.get_cache_from_redis(cache_hash)

        if cache_id is None:
            logger.info("No active cache found. Proceeding to create a new one.")
            cache_id = await self.create_cache(system_prompt)
            await self.save_cache_to_redis(cache_hash, cache_id)
        else:
            logger.info(f"Reusing existing cache ID: {cache_id}")

        logger.info("Gemini request preparation complete.")
        return PreparedGeminiRequest(
            cache_id=cache_id,
            system_prompt=system_prompt,
            messages=remaining,
        )
