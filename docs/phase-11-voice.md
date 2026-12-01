# Phase 11: Voice input and output

Voice support is a modality adapter. `SpeechToTextProvider` and `TextToSpeechProvider` are
replaceable protocols. Configure each active provider as a trusted Python import path
(`module:Class`) with its options in environment-backed JSON settings. Credentials belong in the
deployment secret configuration and are passed to providers through options; no provider key or
vendor is built into the application. `disabled` is the default.

`POST /requests` accepts typed generic text and calls the configured shared text handler.
`POST /voice/requests` accepts an `audio/*` body, transcribes it, and calls that exact same
`UserRequestService.submit_text` method. The voice service performs no intent, schema, query, or
dashboard processing. `POST /voice/synthesize` returns audio for supplied text. All calls have
configurable limits/timeouts and sanitized provider errors.

The application composition layer must register its existing typed analytics handler on
`app.state.text_request_handler` (or install a ready `app.state.user_request_service`). This keeps
both typed and transcribed requests on the same existing analytics pipeline while allowing speech
providers and the handler to be replaced independently.
