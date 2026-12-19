# Doorline API

Doorline is a property discovery and viewing platform. Buyers can search for rental homes, homes for sale, and land by text or voice. Owners publish listings, manage viewing times, and respond to requests. The Super admin workspace manages the assistant's instructions, knowledge base, and AI usage reports. Payments are outside the booking flow.

## Technology stack

| Layer | Technology | Role |
| --- | --- | --- |
| Web | Next.js, React, TypeScript | Buyer chat, owner workspace, and Super admin dashboard in the separate `Voice-frontend` project |
| API | Python, FastAPI, Uvicorn | Authentication, listings, conversations, viewings, document imports, and AI endpoints |
| AI orchestration | LangChain | Chat model adapters, tool calls, and conversation context |
| AI providers | Google Gemini and Sarvam AI | Chat and speech. Gemini also generates listing embeddings |
| Data | PostgreSQL, psycopg, Alembic | Application records, migrations, versioned prompts and knowledge base content, and usage records |
| Listing search | PostgreSQL full-text search and pgvector | Keyword search, vector similarity, and ranking inside PostgreSQL |
| Authentication | Passwords and Twilio Verify | Password sign-in using email or mobile. OTP verification for registration and password setup or recovery |

## Run locally

Use Python 3.11 for the backend and Node.js for the frontend. Install PostgreSQL with the pgvector server extension before running migrations.

From `Voice-backend` in Command Prompt:

```cmd
if not exist .env copy .env.example .env
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Set the following values in `.env` before starting the backend.

| Setting | What to configure |
| --- | --- |
| `DATABASE_URL` | Connection to your local PostgreSQL database |
| `FRONTEND_ORIGIN` | Frontend origin, normally `http://localhost:3000` |
| `ADMIN_PHONE` | Super admin mobile number with its country code, such as `+91` followed by ten digits |
| `APP_ENV` and `DEMO_OTP` | `development` and `000000` for local verification without SMS |
| `GEMINI_API_KEY` | Gemini chat, voice, and embeddings |
| `SARVAM_API_KEY` | Sarvam chat and voice |

Configure at least one AI provider to use chat. Apply the migrations and start the API.

```cmd
.\.venv\Scripts\python.exe -m alembic upgrade head
run.cmd
```

The API runs at [localhost:8000](http://localhost:8000). Interactive API documentation is available at [localhost:8000/docs](http://localhost:8000/docs).

In the separate `Voice-frontend` directory, set `NEXT_PUBLIC_API_URL=http://localhost:8000` in the frontend environment and run:

```cmd
npm install
npm run dev
```

Open [localhost:3000](http://localhost:3000). To initialize the Super admin password, choose **Set or reset password** and use the configured admin mobile number.

For production, set `APP_ENV=production`, clear `DEMO_OTP`, and configure `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, and `TWILIO_VERIFY_SERVICE`. The backend validates these settings at startup. Apply migrations before starting the API and serve the app over HTTPS.

### Optional demo data

In development, run the seed to add Kavin's sample rental, sale, and land listings with upcoming viewing times and demo media. The seed prompts for a password if the owner account needs to be created. Use `--index` with a configured Gemini key to generate embeddings for those listings.

```cmd
.\.venv\Scripts\python.exe seed_properties.py
```

## Chat providers and temperature

[chat_providers.py](doorline/services/chat_providers.py) configures LangChain's Gemini and OpenAI-compatible chat adapters. Gemini is attempted first when configured. If it encounters an eligible access, quota, model availability, network, or upstream service error, a configured Sarvam client starts a fresh tool conversation with the original input. Sarvam becomes the first available provider when it is the only one configured.

| Chat provider | Default model | Temperature setting | Default |
| --- | --- | --- | ---: |
| Gemini | `gemini-3.5-flash-lite` | `GEMINI_TEMPERATURE` | 1.0 |
| Sarvam | `sarvam-105b-conversations` | `SARVAM_TEMPERATURE` | 0.3 |

Temperature controls how much the model varies its generated response. The lower Sarvam setting favors more consistent replies. SQL filters and pgvector scores are calculated separately from temperature. Change the defaults through the environment and restart the backend. The model names are configurable through `GEMINI_MODEL` and `SARVAM_MODEL`.

### How Doorline uses the Sarvam API

| Operation | Default | Integration |
| --- | --- | --- |
| Chat completions | `sarvam-105b-conversations` | LangChain calls Sarvam's OpenAI-compatible chat endpoint using `SARVAM_CHAT_BASE`, which defaults to `https://api.sarvam.ai/v2` |
| Speech to text | `saaras:v4` | The backend sends the recording to Sarvam's speech-to-text endpoint in code-mixed transcription mode |
| Text to speech | `bulbul:v3` with speaker `shubh` | The backend sends the reply and target language to Sarvam's text-to-speech endpoint when the full voice reply flow uses Sarvam |

The buyer's browser uses `POST /voice/transcribe` for dictation. The transcript becomes a text message that can be reviewed before sending. The separate `POST /voice/reply` endpoint supports a spoken answer. It runs transcription, chat, and speech generation with one provider per completed attempt. If a provider attempt fails, the endpoint can retry the recording through the other configured provider. Property search can use Gemini embeddings when a Gemini key is configured, including when Sarvam generates the reply.

## Property search algorithm

[listing_search.py](doorline/services/listing_search.py) implements filtered hybrid retrieval.

1. **Interpret the request.** The chat model extracts structured filters, soft preferences, and reply language from the latest message. The backend resolves the requested city against published city names and stored aliases. An ambiguous match produces a clarification.
2. **Filter eligible listings.** PostgreSQL applies the hard constraints to published listings. For example, a request for Chennai land for sale excludes houses and rentals before ranking begins. A filter-only query skips embeddings and returns up to eight eligible listings, newest first. Price discovery can use a separate lowest-price query.
3. **Rank keyword matches.** PostgreSQL builds a `tsvector` from listing text and structured details such as location, apartment name, floor, lift, and parking. It ranks matching terms with `ts_rank_cd`.
4. **Rank semantic matches.** When a soft preference is available and the embedding path is enabled, Gemini Embedding 2 produces a 768-dimensional query vector. pgvector compares it with current listing vectors using cosine distance.
5. **Combine rankings.** Each ranking contributes up to 20 candidates. Reciprocal rank fusion sums `1 / (60 + rank)` across the available rankings. The final query returns up to eight eligible listings. Keyword ranking remains available if embeddings cannot be used.

Published listings are indexed after creation or editing. A vector is eligible only when its model and source text match the current listing. To index existing published listings or retry indexing, run:

```cmd
.\.venv\Scripts\python.exe index_listings.py
```

## Prompt and knowledge base

The Super admin can edit the built-in instructions, add custom instructions, and use version history to test or republish an earlier version. Drafts and published versions are stored in PostgreSQL. Published changes take effect on the next chat turn.

Knowledge base articles can be typed directly or imported from Word (`.docx`), text-based PDF, or plain text. The import extracts editable text before publication. The chat retrieves matching passages from published articles by keyword. Property facts and viewing availability are retrieved through listing and viewing tools.

## Sarvam cost estimates


Set these rates in the backend `.env` in INR.

| Setting | Quantity charged | Rate unit |
| --- | --- | --- |
| `LLM_INPUT_INR_PER_MILLION` | Input tokens minus cached input tokens | Per million tokens |
| `LLM_CACHED_INR_PER_MILLION` | Cached input tokens | Per million tokens |
| `LLM_OUTPUT_INR_PER_MILLION` | Output tokens | Per million tokens |
| `STT_INR_PER_MINUTE` | Audio duration in seconds divided by 60 | Per minute |
| `TTS_INR_PER_THOUSAND` | Characters sent for speech synthesis | Per 1,000 characters |

### Worked example

These rates are illustrative. Use the rates for your Sarvam account in `.env`.

Suppose Sarvam reports 77,106 input tokens, including 53,440 cached input tokens, and 2,606 output tokens. The uncached input is 23,666 tokens. Total tokens are 79,712 because the cached tokens are already counted in the input.

| Charge | Calculation | Estimated cost |
| --- | --- | --- |
| Uncached input | 23,666 ÷ 1,000,000 × ₹10 | ₹0.23666 |
| Cached input | 53,440 ÷ 1,000,000 × ₹2 | ₹0.10688 |
| Output | 2,606 ÷ 1,000,000 × ₹30 | ₹0.07818 |

The estimated chat cost is **₹0.42172**.

- **Speech to text** for 84 seconds at ₹0.50 per minute costs `84 ÷ 60 × ₹0.50 = ₹0.70`.
- **Text to speech** for 362 characters at ₹3 per 1,000 characters costs `362 ÷ 1,000 × ₹3 = ₹1.086`.

The Super admin dashboard sums stored call estimates by provider, service, and model for the selected date range. A call with a missing required rate or usage count appears under **Calls without an estimate**. Updating rates affects estimates recorded for future calls.

## Backend project layout

| Path | Responsibility |
| --- | --- |
| [app.py](app.py) | Application startup, database lifecycle, and route registration |
| [doorline/routes](doorline/routes) | Authentication, listings, viewings, chat-related APIs, media, and administration |
| [doorline/services/assistant.py](doorline/services/assistant.py) | Prompt assembly, conversations, tool execution, and chat metering |
| [doorline/services/voice.py](doorline/services/voice.py) | Gemini and Sarvam speech requests and usage tracking |
| [doorline/services/listing_search.py](doorline/services/listing_search.py) | Listing filters, embedding indexing, and hybrid ranking |
| [migrations/versions](migrations/versions) | PostgreSQL schema changes, including pgvector, conversations, and listing media |
| [seed_properties.py](seed_properties.py) | Development sample listings, media, and viewing availability |

## Verify a local setup

1. Create a seller and buyer with separate mobile numbers. Publish a property and add a future viewing slot from the owner workspace.
2. Search by city and listing type in buyer chat, open the listing, and request a viewing. Approve it from the owner workspace and check its status under **My viewings**.
3. In Super admin, publish a knowledge base article and ask a related question in chat. Check **AI usage** for the provider, model, and any available cost estimate.
