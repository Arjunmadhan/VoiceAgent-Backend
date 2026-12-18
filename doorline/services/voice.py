import base64
import binascii
import io
import json
import os
import re
import wave
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

import httpx
from fastapi import HTTPException

from doorline.database import query
from doorline.services.assistant import ProviderFailure
from doorline.services.usage import cost, usage

MAX_RECORDING_BYTES = 2_000_000
MAX_RECORDING_SECONDS = 30
SARVAM_SPEECH_LANGUAGES = frozenset({
    "bn-IN", "en-IN", "gu-IN", "hi-IN", "kn-IN", "ml-IN", "mr-IN", "od-IN", "pa-IN", "ta-IN", "te-IN",
})
LANGUAGE_CODE = re.compile(r"[a-z]{2,3}(?:-[A-Z]{2})?")


@dataclass(frozen=True)
class Recording:
    contents: bytes
    seconds: Decimal

    @classmethod
    def from_upload(cls, upload):
        contents = upload.file.read(MAX_RECORDING_BYTES + 1)
        if len(contents) > MAX_RECORDING_BYTES:
            raise HTTPException(413, "Record a shorter message.")
        try:
            with wave.open(io.BytesIO(contents)) as recording:
                frames = recording.getnframes()
                seconds = Decimal(frames) / recording.getframerate()
                expected_bytes = frames * recording.getsampwidth() * recording.getnchannels()
                if not 0 < seconds <= MAX_RECORDING_SECONDS:
                    raise HTTPException(422, "Record up to 30 seconds.")
                if len(recording.readframes(frames)) != expected_bytes:
                    raise ValueError("Incomplete WAV")
        except (wave.Error, EOFError, ZeroDivisionError, ValueError):
            raise HTTPException(422, "The recording format is invalid.") from None
        return cls(contents, seconds)


@dataclass(frozen=True)
class Transcript:
    text: str
    language_code: str | None


class SpeechUnavailable(Exception):
    status_code = 502


def api_request(url, headers, **kwargs):
    response = httpx.post(url, headers=headers, timeout=35, **kwargs)
    response.raise_for_status()
    return response.json()


def gemini_request(provider, path, payload):
    return api_request(
        "https://generativelanguage.googleapis.com/v1beta/" + path,
        {"x-goog-api-key": provider.api_key},
        json=payload,
    )


def sarvam_request(provider, path, **kwargs):
    return api_request(f"https://api.sarvam.ai/{path}", {"api-subscription-key": provider.api_key}, **kwargs)


def transcript(text, language):
    cleaned = text.strip()
    if not cleaned or len(cleaned) > 3000:
        raise SpeechUnavailable("Missing or oversized transcript")
    if not isinstance(language, str) or not LANGUAGE_CODE.fullmatch(language):
        language = None
    return Transcript(cleaned, language)


def measured_units(value):
    return value.quantize(Decimal(1), rounding=ROUND_HALF_UP)


def gemini_speech_usage(turn, stage, model, result, units):
    raw = result.get("usageMetadata") or result.get("usage") or {}
    input_tokens = raw.get("promptTokenCount", raw.get("total_input_tokens"))
    output = raw.get("candidatesTokenCount", raw.get("total_output_tokens"))
    if "candidatesTokenCount" in raw:
        output += raw.get("thoughtsTokenCount") or 0
    estimate = cost((input_tokens, f"GEMINI_{stage}_INPUT_INR_PER_MILLION", 1000000),
                    (output, f"GEMINI_{stage}_OUTPUT_INR_PER_MILLION", 1000000))
    usage(query, turn, stage, model, result.get("responseId") or result.get("id"), input_tokens,
          output=output, units=units, estimate=estimate, provider="gemini")


def gemini_transcribe(provider, model, recording, turn):
    payload = {
        "contents": [{"role": "user", "parts": [
            {"text": "Write only what the speaker says, in the original language. Use Tamil script for spoken "
                     "Tamil and Latin script for spoken English. For other languages, use their usual writing "
                     "system. In mixed-language speech, preserve the language of each word. Do not translate "
                     "or romanize Tamil. Preserve names and numbers. Return empty text when speech is "
                     "unintelligible, and null if the language code is unknown."},
            {"inlineData": {"mimeType": "audio/wav", "data": base64.b64encode(recording.contents).decode()}},
        ]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseSchema": {
                "type": "OBJECT",
                "properties": {
                    "text": {"type": "STRING"},
                    "language_code": {"type": "STRING", "nullable": True},
                },
                "required": ["text", "language_code"],
            },
        },
    }
    result = gemini_request(provider, f"models/{model}:generateContent", payload)
    gemini_speech_usage(turn, "STT", model, result, measured_units(recording.seconds))
    if (result.get("promptFeedback") or {}).get("blockReason"):
        raise HTTPException(422, "This recording could not be transcribed.")
    candidate = result["candidates"][0]
    if candidate.get("finishReason") in {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST"}:
        raise HTTPException(422, "This recording could not be transcribed.")
    raw = "".join(part.get("text", "") for part in candidate["content"]["parts"] if not part.get("thought"))
    data = json.loads(raw)
    return transcript(data["text"], data.get("language_code"))


def sarvam_transcribe(provider, model, recording, turn):
    result = sarvam_request(
        provider, "speech-to-text",
        files={"file": ("speech.wav", recording.contents, "audio/wav")},
        data={"model": model, "language_code": "unknown", "mode": "codemix"},
    )
    units = measured_units(recording.seconds)
    usage(query, turn, "STT", model, result.get("request_id"), units=units,
          estimate=cost((units, "STT_INR_PER_MINUTE", 60)))
    return transcript(result["transcript"], result.get("language_code"))


def transcribe(provider, recording, turn):
    is_gemini = provider.name == "gemini"
    model = (os.getenv("GEMINI_STT_MODEL") or provider.model) if is_gemini else (
        os.getenv("SARVAM_STT_MODEL") or "saaras:v4")
    try:
        if is_gemini:
            return gemini_transcribe(provider, model, recording, turn)
        return sarvam_transcribe(provider, model, recording, turn)
    except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError, SpeechUnavailable) as error:
        if not isinstance(error, SpeechUnavailable):
            usage(query, turn, "STT", model, provider=provider.name)
        upstream = error if isinstance(error, (httpx.HTTPError, SpeechUnavailable)) else SpeechUnavailable(
            "Invalid transcription response")
        raise ProviderFailure(upstream) from error


def read_wav(encoded):
    try:
        audio = base64.b64decode(encoded, validate=True)
        with wave.open(io.BytesIO(audio)) as recording:
            if recording.getnframes() == 0:
                raise ValueError("Empty WAV")
    except (binascii.Error, TypeError, ValueError, wave.Error, EOFError):
        raise SpeechUnavailable("Invalid audio response") from None
    return encoded


def gemini_speak(provider, model, text, turn):
    result = gemini_request(provider, "interactions", {
        "model": model,
        "input": [{"type": "user_input", "content": [{"type": "text", "text": text}]}],
        "response_format": {"type": "audio", "mime_type": "audio/wav"},
        "generation_config": {"speech_config": [{"voice": os.getenv("GEMINI_TTS_VOICE") or "Kore"}]},
    })
    gemini_speech_usage(turn, "TTS", model, result, len(text))
    audio = next((part.get("data") for step in reversed(result.get("steps", []))
                  if step.get("type") == "model_output"
                  for part in reversed(step.get("content", [])) if part.get("type") == "audio"), None)
    return read_wav(audio)


def sarvam_speak(provider, model, text, language, turn):
    if not language:
        language = "ta-IN" if re.search(r"[\u0B80-\u0BFF]", text) else "en-IN"
    language = language.split("-", 1)[0] + "-IN" if language not in SARVAM_SPEECH_LANGUAGES else language
    if language not in SARVAM_SPEECH_LANGUAGES:
        raise SpeechUnavailable("Unsupported Sarvam spoken language")
    result = sarvam_request(provider, "text-to-speech", json={
        "text": text, "language_code": language, "model": model,
        "speaker": os.getenv("SARVAM_TTS_SPEAKER") or "shubh",
    })
    usage(query, turn, "TTS", model, result.get("request_id"), units=len(text),
          estimate=cost((len(text), "TTS_INR_PER_THOUSAND", 1000)))
    return read_wav(result["audios"][0])


def speak(provider, text, language, turn):
    is_gemini = provider.name == "gemini"
    model = (os.getenv("GEMINI_TTS_MODEL") or "gemini-3.8-flash-lite-tts") if is_gemini else (
        os.getenv("SARVAM_TTS_MODEL") or "bulbul:v3")
    try:
        if is_gemini:
            return gemini_speak(provider, model, text[:1200], turn)
        return sarvam_speak(provider, model, text[:1200], language, turn)
    except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError, SpeechUnavailable) as error:
        if not isinstance(error, SpeechUnavailable):
            usage(query, turn, "TTS", model, provider=provider.name)
        upstream = error if isinstance(error, (httpx.HTTPError, SpeechUnavailable)) else SpeechUnavailable(
            "Invalid synthesis response")
        raise ProviderFailure(upstream) from error
