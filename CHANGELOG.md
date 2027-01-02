# Changelog

All notable changes to this project are documented here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
See [Releases](README.md#releases) for how a release is cut.

## [Unreleased]

### Added
- **A `replay_reasoning` setting, on for NRP `deepseek-v4-flash` (#274).** `GET /v1/models` lists it on
  every tier that offers the model. glen-harness then sends the model its own reasoning back within
  a turn, which cut its tool calls in benchmarks. Clients that do not know the setting ignore it.
- **Signed-in `schmidtdse` apps can use their own key (#266).** `schmidtdse/make-secrets.sh` also
  issues the geo-query tokens of bosl-high-seas-private, cacao-internal, coasts, tpl-internal and
  wallacea-internal as client keys, so the logs and budgets show the app and not the namespace. The
  shared keys for each tier are unchanged.
- **Reasoning levels for NRP `glm-5`, `minimax-m2` and `gpt-oss` (#214).** `glm-5` lists low, high
  and max, and `minimax-m2` low, medium, high and max; both default to max, which sends nothing, so
  a request with no level is unchanged. `gpt-oss` lists low, medium and high, and now gets `medium`
  when a client sends no reasoning field. `glm-5` loses its on/off toggle, which did nothing: NRP
  documents the model as always thinking, and it still reasoned with `enable_thinking: false`.
- **An `identities` map in `config.json` sets an app's tier by name (#266).** The key only proves
  which app is calling, so moving an app to another tier is a config edit and a restart, with the
  same key. It lists the 29 names in the `biodiversity` keys file, each on the tier its prefix already
  gave it, so no app changes tier. A name it does not list keeps its prefix's tier; the shared
  `schmidtdse` keys do, since three tiers use that one name.
- **A `traffic_class` column in the consolidated logs, session view and session rollup (#152).**
  It is `live`, `test` or `benchmark`, worked out from the key's tier, the origin and
  `X-Client`. `key_name`, `tier` and `upstream_provider` are now flat columns too. Both
  consolidation jobs rebuild older files, so the columns cover the logs back to April 2026. The
  rebuild streams through local disk, since holding November in memory ran out at 4 GB.
- **`upstream_model` on response rows (#263).** The model the backend says answered, when it differs from
  the logged `model`. It names the checkpoint behind a floating id or an alias.
- **Tests for the consolidation jobs.** `test_consolidate.py` runs the code embedded in both
  CronJob manifests against a bucket on disk.

### Changed
- **`nemotron-3.5-decision` is no longer offered as a chat model.** It is a decision model whose chat
  endpoint returns nonsense, and apps listed it because they take whatever a DSE host serves. The
  new `decision_models` list on a provider keeps such models out of discovery; a chat call gets a 403.
- **Models on a DSE host that is down are no longer listed.** After five minutes without a model
  list (`DISCOVERY_HOST_DOWN_SECONDS`), the host counts as serving nothing until it answers again.
  Before, its last list was kept for as long as the pod ran, so apps kept offering models that
  failed with a 502. NRP and other providers outside a group keep their last list, as before.
- **`schmidtdse/README.md` no longer describes a weekly reset.** The namespace is on NRP's exception
  list, and the job that recreated its Deployments was removed on 2026-12-28.
- **`coasts` is on `bosl-private` in `identities` (#266).** That is the tier it already runs on in
  `schmidtdse` through the shared key. The entry said `private`, which would have billed it apart
  from BOSL once BOSL has its own OpenRouter key.
- **Pod logs no longer show chat text (#269).** The proxy prints only metadata for each call: app,
  key name, tier, model, sizes, tokens, latency and error status. Questions, answers, tool calls and
  results, and upstream error bodies go only to the log bucket, whose records are unchanged. A
  deployment with no S3 credentials still prints full records, since stdout is then its only log.
- **Every OpenRouter call requires zero data retention.** It also skips OpenAI, Google
  and Azure, which may keep prompts for abuse review. The proxy sends both rules on all three OpenRouter
  routes, set by a provider's new `routing` field, and a client cannot turn them off.
- **`openai/gpt-6-luna` is no longer offered.** It was in `benchmark-paid` only, and no tier now offers an
  OpenAI or Google model through OpenRouter.
- **App-facing DeepSeek entries follow the latest Flash (#263).** The private default, its `:nitro`
  variant and public's `deepseek-or` use OpenRouter's `~deepseek/deepseek-flash-latest` in place of the
  1214 checkpoint, so a new release needs no edit here. `benchmark-paid` keeps 1214. A client that
  names the 1214 id on an app tier now gets a 403.
- **The session rollup's `app` uses the logged app name when there is one (#152)**, and the
  hostname otherwise. An app whose hostname differs from its name (`wetlands-v2` at
  `wetlands.nrp-nautilus.io`) now has its own name from 2026-11 on.

## [0.3.1] - 2026-12-30

### Added
- **Reasoning levels for the Qwen and OpenRouter DeepSeek models apps can pick (#214).** NRP
  `qwen3-small` and `qwen3` list none, low, medium and max; NRP `qwen4-35b-a3b` and OpenRouter's
  DeepSeek 1214 (regular, `:nitro` and `deepseek-or`) list none, low, high and max. The Qwen
  models had only an on/off toggle, and the OpenRouter ones had no control. A request that
  picks no level is unchanged on the Qwen models.
- **OpenRouter's DeepSeek 1214 defaults to `low` (#214).** It ran at OpenRouter's own default,
  `high`. NRP's copy of the same checkpoint already defaults to `low`: on the benchmark it took
  a median of 27 s a question against 48 s for that server's default, and passed 97.3% against
  99.1%. `benchmark-paid` calls do not get this default.
- **A label and default level for `muse-glimmer-1.5`.** It is labelled `muse-glimmer-1.5 (DSE)`
  and defaults to `high`, its server's own default effort. That is the setting glen-benchmark's
  judge-free run `mgh1220` (2026-12-20) used, since it sent no reasoning field. Its levels, from
  discovery (#252), are low, medium, high and max (`xhigh`).
- **Reasoning levels from discovery (#252).** A self-hosted model with no `reasoning_levels`
  entry now gets its levels from what its server advertises in `/v1/models`
  (`reasoning.supported_efforts`). `max` maps to the server's `max`, else `xhigh`. `none` is
  offered only when the server also reports `capabilities.thinking_switch`. A configured entry
  still wins for that model. So `deepseek-nimbus` (DeepSeek-V4.1-Flash-1214) lists none, low,
  medium, high and max, and `muse-glimmer-1.5` lists low, medium, high and max: it still
  reasons with `none` or `enable_thinking: false`. `deepseek-nimbus` defaults to `low`, as NRP's
  copy of the same checkpoint does.
  Discovery also reads `context_length` when a server gives no `max_model_len`.

### Changed
- **Benchmark calls no longer fall back to another model (#247).** A tier can set
  `"fallbacks": false`, and `benchmark-free` and `benchmark-paid` do. Their calls get the
  backend's own error, or a 404 when the model isn't being served, instead of a substitute's
  answer. App tiers are unchanged.
- **OpenRouter's DeepSeek V4.1 Flash moves to the 1214 checkpoint everywhere.** It replaces 1017
  as the private default and its `:nitro` variant (`bosl-private` inherits both), as the model
  behind public's `deepseek-or`, and as the `benchmark-paid` default. No tier offers 1017 any
  more: a client that names a 1017 id gets a 403.
- **Proxy pods stay off `nautilus-it-gpu06.fullerton.edu`.** The node drops packets over about
  1.2 KB, so large requests and replies hang while health checks still pass. Both NRP deployments
  use this rule. SchmidtDSE/geo-query#673 tracks when it can be removed.
- **`deepseek-nimbus` points at `deepseek-v41-flash-1214`.** nimbus2 replaced the older
  `deepseek-v4-flash` checkpoint with the 1214 one, so the old alias matched nothing.

### Removed
- **The project `.mcp.json`.** Its `duckdb-geo` entry had no credentials, and the server now
  requires a bearer token. The entry overrode a working user-scope one, so sessions in this repo
  could not connect. Configure `duckdb-geo` at user scope instead.

## [0.3.0] - 2026-12-20

### Added
- **A `max` level for NRP `deepseek-v4-flash` (#214).** It sends no effort field, so the
  server's own default applies. That default reasons more than `high`: on the four-level
  benchmark it passed 99.1% against 96.4% for `high` and 97.3% for `low`, at a median of
  48 s per question against 27 s for `low`. Until now no level could reach it. The default
  stays `low`.
- **NRP `deepseek-v4-flash` gets none, low and high levels instead of a toggle (#214).**
  NRP now serves DeepSeek-V4.1-Flash-1214, which takes `reasoning_effort` low, high,
  xhigh, max or 1–100 and rejects `medium` with a 400. `none` turns thinking off (the
  toggle's off), and `low` and `high` pass through as `reasoning_effort`. On the benchmark,
  `low` used about half the completion tokens of the default at nearly the same pass rate.
  Its default level is `low` (#249): on the judge-free suite (225 cells per arm), low cut
  median time per question from 72 s to 40 s and median completion tokens from 2,971 to
  1,398 against thinking on with no effort sent, at the same accuracy within noise
  (98.2% vs 96.9%). The default applies only to requests that send no `reasoning_level`,
  `reasoning_effort` or `enable_thinking`, on every tier; raw fields still win. A picked level
  skips fallbacks that cannot translate it, and none of this model's fallbacks have levels.

## [0.2.0] - 2026-12-18

### Changed
- **wyoming uses the `dse` tier, and `qwen4-nimbus` is that tier's default.** The
  `wyoming` tier and its budget entries are gone; wyoming's key moves from
  `wyoming/wyoming` to `dse/wyoming` in the keys file (same key value). The `dse` tier
  now defaults to `qwen4-nimbus` instead of `qwen3.8`.

### Added
- **A `bosl-private` key on the schmidtdse proxy.** `schmidtdse/make-secrets.sh` now issues
  every entry of `open-llm-proxy-namespace-keys` as `<tier>/schmidtdse`, not just `public`
  and `private`. A `bosl-private` entry gives apps there the `bosl-private` tier, whose
  default is Ergo 1.0 Nitro (#237). coasts and BOSL's signed-in app are its first users.
- **NRP's `qwen4-35b-a3b` in `benchmark-free`.** The tier had it only through `auto`
  while the name meant DSE's copy; after #236 the benchmark key got a 403 for it.
- **A `dse` tier for apps that want no outside provider.** It offers only DSE-hosted
  models: `qwen3.8` (default), `qwen4-nimbus`, `deepseek-nimbus` and whatever else a DSE
  host serves. Limits and budgets match public. Keys take the prefix `dse/`.
- **`qwen4-nimbus`: DSE's copy of Qwen4 35B-A3B, selectable on its own.** NRP now also
  serves `qwen4-35b-a3b`, and discovery was sending every call for that name to NRP. The
  DSE group now aliases its copy as `qwen4-nimbus`. Plain `qwen4-35b-a3b` is NRP's
  (labelled "(NRP)", with an `enable_thinking` switch). Public, wyoming and private list
  both. The `deepseek-v4-flash` and `deepseek-or` fallbacks use `qwen4-nimbus`, so they
  stay on DSE when NRP refuses a call.
- **`amazon/ergo-1.0:nitro` in the private tier**, labelled "Ergo 1.0 Nitro (openrouter)",
  on the main OpenRouter key. `bosl-private` gets it through `extends`; no public tier does.
- **`amazon/ergo-1.0:nitro` in the `benchmark-paid` tier (#233)**, so glen-benchmark can
  screen Amazon Ergo. `:nitro` sorts OpenRouter's hosts by throughput. No app tier gets it.
- **`bosl-public` and `bosl-private` tiers for the BOSL High Seas apps.** They extend
  `public` and `private`, so each app keeps its current list for now and can take models
  of its own later without touching the shared tiers. Their budgets match their parents'.

### Changed
- **`bosl-private` defaults to `amazon/ergo-1.0:nitro`.** BOSL's signed-in High Seas app
  opens on Ergo 1.0 Nitro. Its list is unchanged, and `bosl-public` keeps public's default.
- **Public tier pruned to fast models.** Public and wyoming now list `deepseek-v4-flash`
  (still the default), `qwen3-small`, `qwen4-35b-a3b` and `qwen3.8`, plus `deepseek-or`
  in public only, and keep `auto: ["dse"]`. `glm-5`, `kimi`, `qwen3`, `minimax-m2` and
  `gemma` leave both tiers: on the glen-benchmark leaderboard they are no more accurate
  than the models kept and are up to five times slower. glen builds its picker from
  `/v1/models`, so app pickers follow with no app change; `bosl-public` follows through
  `extends`. All stay in `benchmark-free`.
- **NRP `deepseek-v4-flash` falls back to whichever DSE model is hosted**, in order:
  `qwen3.8`, `qwen4-35b-a3b`, then `deepseek-nimbus`. A substitute no host serves is
  skipped, so the chain follows the DSE hosting choice. `deepseek-or` uses the same
  chain after `deepseek-v4-flash`.
- **`qwen4-35b-a3b` is listed in the public and wyoming tiers**, as it already was in
  private. Both tiers already offered it through `auto: ["dse"]` while a DSE host served
  it; it is now a declared member of each list.
- **`glm-5.3-flash` lists low, high and max, with max as its default.** `max` joins the
  shared reasoning levels, for models whose top setting is above `high`. A level may now
  translate to `{"server_default": true}`, which sends no reasoning field. GLM's `max`
  uses it, because its template turns every effort but Low and High into Max. So a
  request with no level sends what it sent before, and `/v1/models` now shows
  `reasoning_level: "max"`, so a selector can show the level in use and offer it.
- **DSE models are no longer tied to a host.** The four DSE hosts (vllm-nimbus,
  vllm-nimbus2, vllm-nimbus3, gemma4-nimbus) are now one `dse` provider group with an
  `endpoints` map. Its `model_aliases`, `thinking_models` and `reasoning_levels` hold for
  every host, and discovery sends each model to whichever host serves it. So
  `qwen4-35b-a3b`, which moved to vllm-nimbus3, keeps its thinking switch there, and
  `deepseek-nimbus` keeps its name on any host. A model served nowhere gets the
  "not currently served" 404 from the first DSE host, not a call to NRP. Logs still
  name the host (`nimbus3`), and tiers' `auto` lists name `dse`.
- **A declared DSE id follows its model to whichever host serves it.** An id listed in a
  provider's `models` used to route to that provider even after discovery showed it
  serving something else, so `glm-5.3-flash` on the vllm-nimbus2 pair was sent to
  vllm-nimbus and got a 404. Now the call goes to the provider that discovery shows
  serving the id. The declared provider still wins when it serves the id, or when no
  other provider does. nimbus2 gets the `glm-5.3-flash` low/high levels and the
  `mimo-v2.6-flash` thinking switch, because those settings are per provider.
- **DSE model names follow the glen-benchmark round of 2026-12-07.** The nimbus host now
  lists `qwen4-35b-a3b` and `qwen3.8` (Qwen3.8 Flash Next), both with thinking, labeled
  `qwen4-35b-a3b (DSE)` and `qwen3.8 (DSE)`. The stale `qwen` id, which vllm-nimbus no
  longer serves, and the retired `qwen3.6-35b-a3b` are gone.
- **The private tier offers `qwen4-35b-a3b` (DSE).** The private tier has no `auto` host
  list, so before this change it could not reach the model.
- **The private tier offers `qwen3` (NRP) in place of `gemma` (NRP).** In the
  glen-benchmark judge-free round r1202 (58 questions, 3 trials), `qwen3` with thinking
  scored 98.8% with a 128 s median, and `gemma` 95.4% with 117 s. `deepseek-nimbus`
  (DSE) stays in the list.
- **`inkling-2-mini` lists low, medium and high, not none.** Its `none` is the template's
  lowest effort (0) and still thinks, so in a level selector it read as "no thinking". A
  `none` request now gets a 400 listing the three levels.
- **Model labels follow the benchmark's naming.** NRP and DSE models are labeled by
  their route id and host, as on the glen-benchmark dashboard: `deepseek-v4-flash (NRP)`,
  `glm-5.3-flash (DSE)`. OpenRouter models are labeled by model name and
  `(openrouter)`, such as `MiMo V2.6 Flash (openrouter)`, and the benchmark-paid models,
  which had no label, now have one.
- **`gpt-oss` and `gemma-small` leave the public tier.** They stay in `benchmark-free`.
- **`reasoning_toggle` is derived from `thinking_models` (#214).** `/v1/models` lists
  `settings.reasoning_toggle: true` for every model whose listed route has it in
  `thinking_models`, discovered models included, so glen shows its 🧠 on/off toggle. The
  toggle is not written in the `models` map any more; a hand-set value there still wins
  (`false` hides it), and a model with reasoning levels drops it. Its default is left unset,
  so glen starts it on, as these models already ran. `qwen3.6-35b-a3b` on nimbus (Qwen3
  reasoning parser) gains its `enable_thinking` switch.

### Removed
- **The shared `proxy-key` and the `no-harness` key are retired (#204).** The NRP
  Deployments no longer set `PROXY_KEY` (logged as `primary`; last used 2026-11-17, by
  `agent-check` test origins only). `proxy-key` is removed from `open-llm-proxy-secrets` in
  `biodiversity` and `schmidtdse`, and `no-harness` (unused since 2026-11-10) from
  `biodiversity/open-llm-proxy-app-keys` and the proxy's keys file. Every client has its own
  key. `/health` now reports `client_keys`, the number of accepted keys. The code still
  accepts `PROXY_KEY` where a deployment sets it (the parked cirrus manifests do).

### Added
- **`glm-5.3-flash` gets low and high levels instead of a toggle (#214).** Its template has no
  `enable_thinking` and always thinks, so the 🧠 toggle #221 gave it did nothing. It honours
  only `Reasoning Effort: Low | High`; every other value, `none` included, becomes Max. nimbus's
  `reasoning_levels` now lists `low` and `high` for it, passed through as `reasoning_effort`,
  and it leaves `thinking_models`. No default is set, so a request without a level keeps the
  server's Max, as before. A `none` request gets a 400 instead of silent maximum reasoning.
- **Reasoning levels for `inkling-2-mini` (#214).** nimbus3's `reasoning_levels` table maps
  none/low/medium/high to the same `reasoning_effort` word, passed through to vLLM; the
  model's chat template turns them into a thinking effort of 0, 0.2, 0.7 and 0.9. `none` is
  the lowest setting, not off: the model still reasons a little. The default is `medium`,
  the server's own default (k8s#286). `/v1/models` lists the level selector for it, so glen
  shows that instead of a toggle.
- **A `wyoming` tier with no OpenRouter models (#219).** The wyoming app must never offer an
  OpenRouter model, and `public` now lists `deepseek-or`. The new tier is the public list
  without it, with the same DSE `auto` providers, default (`deepseek-v4-flash`), limits and
  budgets. wyoming's key moves from `public/wyoming` to `wyoming/wyoming` in
  `open-llm-proxy-client-keys`; the key itself is unchanged.
- **`inkling-2-mini` on the DSE `nimbus3` host, for the benchmark.** A new provider,
  `nimbus3` (`vllm-nimbus3.carlboettiger.info`, the same `NIMBUS_API_KEY` as the other DSE
  hosts), serves `inkling-2-mini`. Like the other DSE hosts, its served models are
  discovered into the `public` and `benchmark-free` tiers. The server applies medium reasoning effort by default (k8s#286).
- **Shared reasoning levels, translated per provider (#214).** A request may carry
  `reasoning_level` (`none`/`low`/`medium`/`high`). Each provider's `reasoning_levels`
  table translates it per model into `reasoning_effort` and/or `enable_thinking`;
  `/v1/models` advertises `settings.reasoning_levels` from the table and a hand-set default
  `reasoning_level`. Raw `reasoning_effort`/`enable_thinking` override a translated level and
  turn the default off, so current clients are unchanged. An untranslatable level is a 400
  listing the model's levels; fallbacks that can't translate it are skipped. Request rows
  log `reasoning_level`, `reasoning_level_applied` and `reasoning_level_source`. **All tables
  ship empty**: no model has levels until the owner approves entries.
- **Request size limits per tier (#164).** A tier's `limits` cap the request body
  (`body_bytes`), its text (`input_chars`), `messages` and `tools`; over a limit is a 413
  that names it, logged as provider `too-large`. Set from a week of measured traffic: public
  8 MB / 1,000,000 characters / 200 messages / 64 tools; private 8 MB / 3,000,000 / 400 / 64;
  `benchmark-free` and `benchmark-paid` 16 MB / 4,000,000 / 1,500 / 64. The body is checked
  before JSON parsing. Audio does not count as text, and the body limits leave room for about
  3 minutes of voice.
- **`context_length` on each model in `GET /v1/models` (#209).** Tokens, as the entry's own
  field, not in `settings`, and left out when unknown. Discovered from vLLM's `max_model_len`
  for the nimbus servers; set in the `models` map for NRP (read 2026-11-26 from vLLM's
  oversized-`max_tokens` error) and the OpenRouter ids (from OpenRouter's catalog). A
  configured value overrides a discovered one. glen-harness can derive its history budget
  from it (SchmidtDSE/glen-harness#28).
- **A transcription model for each tier, and DSE whisper as a provider (#207).** A tier's
  `transcription_model` is named in `GET /v1/models` beside `default_model`, so apps no
  longer need `transcription_model` in their own config (SchmidtDSE/glen#542). The tier may
  call it without listing it as a chat model. New provider `whisper-cirrus`
  (`whisper-cirrus.carlboettiger.info`, speaches, on the nimbus key) serves `parakeet`
  (parakeet-tdt-0.6b-v3) and `whisper-turbo` (faster-whisper-large-v3-turbo). It is an
  `"api": "audio_transcriptions"` provider: the client sends the same chat request with an
  `input_audio` part as before, and the proxy uploads the audio and returns the transcript
  as a chat completion. Both public and private use `parakeet` (public moves off
  `gemma-small`, which stays a chat model), so private apps have voice input for the first
  time.
- **Thinking switch for MiMo V2.6 Flash and GLM 5.3 Flash on nimbus (#203).** The `nimbus`
  provider passes `enable_thinking` to `mimo-v2.6-flash` and `glm-5.3-flash` through
  `chat_template_kwargs`, and both have labels. MiMo was checked against vllm-nimbus; GLM is
  untested until its recipe is next loaded.
- **`reasoning_effort` is forwarded upstream (#205).** A client's top-level `reasoning_effort`
  goes to the provider verbatim when sent, like the #47 knobs, for models whose chat template
  takes a reasoning level instead of `enable_thinking` (Inkling-2-Mini on vLLM). The proxy does
  not check the value, and the upstream rejects ones it doesn't accept. `enable_thinking`
  handling is unchanged, and nothing is translated into OpenRouter's `reasoning` object (#153).
  The requested level is logged as `reasoning_effort` on the request record, in `entry` only.
- **Request size on each request log row (#164).** `request_bytes` (from `Content-Length`),
  `input_chars` (text in `messages`, including tool-call arguments) and `tools_chars` (the
  serialized `tools` schemas), so limits on oversized requests can be set from measured
  traffic. They are in `entry` only, not flattened Parquet columns. Nothing is rejected yet.
- **A per-tier upstream timeout, 4 hours for the benchmark tiers (#190).** A tier's
  `upstream_timeout_seconds` replaces `UPSTREAM_TIMEOUT_SECONDS` (default 1200) for its calls
  and is inherited through `extends`. `benchmark-free` and `benchmark-paid` set 14400 to match
  glen-benchmark's per-call budget (glen-benchmark#120); every other tier keeps 20 minutes.
  Only the `read` timeout changes.
- **Free and paid benchmark tiers, the paid one on its own capped key.** `benchmark-free`
  holds only NRP and DSE models (the set of glen-benchmark's free runs and NRP judges);
  `benchmark` extends it until the `glen-benchmark` key's line is renamed. `benchmark-paid`
  holds eight paid OpenRouter models for a separate `glen-benchmark-paid` key, and its calls go
  to `openrouter-benchmark`, a second OpenRouter key with its own credit limit
  (`OPENROUTER_BENCHMARK_KEY`, optional Secret `openrouter-benchmark-key`). The OpenRouter ids
  the old `benchmark` tier held and neither new tier lists (GLM-5.2, GLM-5.3, Kimi K3, Claude
  Sonnet 5, MiMo V2.6 Pro, the older DeepSeek V4 Flash ids, the `~` aliases) are dropped.
  `qwen/qwen3.8-flash` was proposed but left out: its only providers are not zero-data-retention,
  and the benchmark key allows ZDR endpoints only.

- **`provider_overrides` on a tier** maps a provider to another for that tier's calls, so one
  tier can reach the same model ids on its own key.

- **OpenRouter's DeepSeek V4 Flash 1017 for public apps, on a capped key.** The public tier
  gains `deepseek-or`, an alias for `deepseek/deepseek-v4.1-flash-1017` served by a new
  `openrouter-public` provider on its own OpenRouter key (`OPENROUTER_PUBLIC_KEY`, optional
  Secret `openrouter-public-key`) with a daily credit limit. When the limit is spent (402/403)
  or the key isn't set, calls go to NRP's `deepseek-v4-flash` and then `deepseek-nimbus`.
  NRP's `deepseek-v4-flash` stays the public default.

- **Served-model discovery and automatic tiers (#194).** A provider with
  `discover_models` is asked what it serves every minute. Its served ids route to it, and
  a model it is known not to serve is left out of `GET /v1/models`; a call for one goes to
  a served fallback or gets a 404 logged as `unavailable`. A tier's new `auto` list names
  providers whose served models it takes whole; other providers stay manual, so a tier
  can take a subset of NRP. Discovery is on for NRP and the DSE servers, never OpenRouter.
  The public tier now takes nimbus, nimbus2 and gemma4-nimbus automatically, and `qwen`
  and `nemotron-3.5-lightning` leave its manual list. gemma4-nimbus is newly offered to
  public apps whenever it is up.

- **DSE Nemotron 3.5 Lightning (`nemotron-3.5-lightning`).** Served on vllm-nimbus
  (NVIDIA-Nemotron-3.5-Lightning-30B-A3B-NVFP4) and listed in the public tier beside the
  other DSE models, so private and benchmark keys get it too. Thinking is on by default and
  is switched with `enable_thinking`.

- **Fallback chains, and fallback on a spent spending cap.** A `fallbacks` value can now be a
  list of substitutes, tried in order until one answers; a single model still works. A
  provider can set `fallback_statuses` to choose which of its error statuses move a call on
  (default 429 and 5xx). This lets a public-tier model run on its own OpenRouter key with a
  daily credit limit: list 402 and 403 there, and once the limit is spent, calls go on to NRP
  and then DSE instead of failing. Substitutes outside the caller's tier or without a key are
  skipped. When more than one backend refused, the response row lists them all in
  `fallback_attempts`; `fallback_from` still holds the first.

- **Settings for each model in `config.json`, returned by `GET /v1/models`.** A new top-level
  `models` map holds settings by model id, named as in glen's `llm_models`: `label`,
  `temperature`, `top_p`, `seed`, `max_tokens`, `llm_timeout_seconds`, `reasoning_toggle`,
  `reasoning_default` and `prompt_cache`. Each `/v1/models` entry carries its model's
  settings as `settings`. They are defaults for the client, which an app's own config
  overrides, and the proxy enforces none of them. The shipped map holds the picker labels
  the apps already used. Unknown keys pass through with a startup warning.

- **`extends` on a tier.** A tier lists only what it adds to another: its parent's models
  come first, and it inherits the parent's `default_model` unless it sets one. The shipped
  `private` extends `public` and `benchmark` extends `private`; the resolved lists are
  unchanged. An unknown parent or a cycle stops the proxy at startup.

- **A `benchmark` model tier for the glen-benchmark key (#175).** It holds the private list
  plus the benchmark's candidates and judges that no app offers: `z-ai/glm-5.3-flash` (a
  member of the default judge panel), `deepseek/deepseek-v4.1-flash-1017`,
  `nvidia/nemotron-3.5-super-vl` and `reflection/beam-1.0-501b-a23b`. A new candidate is a
  one-line addition here and is not offered to any app. The tier has no budget limits. The
  key moved from `private/glen-benchmark` to `benchmark/glen-benchmark` in the keys file of
  the `open-llm-proxy-client-keys` Secret on 2026-11-10.

- **Automatic fallback from NRP's DeepSeek to the DSE copy.** A new `fallbacks` map names a
  substitute model for each primary. When NRP refuses `deepseek-v4-flash` with a 429 or 5xx,
  or cannot be reached, the proxy retries the call once as `deepseek-nimbus` on vllm-nimbus2.
  The response row names the model and provider that answered, and `fallback_from` records
  the refused attempt (provider, model, status, error, latency). 4xx errors and read
  timeouts do not fall back, and the substitute must be in the caller's tier.

- **`model_aliases` per provider**: maps a proxy model id to the id the upstream server
  uses, so two backends serving the same model name don't collide in routing. Requests
  are sent under the upstream id; responses, logs, tiers and `thinking_models` use the
  proxy id.

- **A second NRP deployment in `schmidtdse`** (`schmidtdse/`). Since the Nov 7 2026 incident,
  pods outside `biodiversity` cannot connect into it, so tpl-ca, bosl-high-seas and the other
  `schmidtdse` apps lost the LLM. The new directory is a kustomize overlay of the root
  manifests (same code, `config.json` and log bucket; own Service, redis and client keys
  limited to the `schmidtdse` apps). It uses its own OpenRouter key; `make-secrets.sh` sets
  that and copies the rest. Its logs go to their own rustfs bucket,
  `logs-open-llm-proxy-schmidtdse`, under a key scoped to that bucket, with their own
  consolidation CronJobs.

- **`app` log field from the `X-Glen-App` header.** Each app's nginx names itself, so traffic
  stays attributable when several apps share one namespace key. A label, not authentication.

### Changed
- **The cirrus README names the lab's object store `s3.carlboettiger.info` (#196).** The
  office MinIO became a RustFS server on 2026-11-18, and the `minio.carlboettiger.info` alias
  will be retired.
- **The private tier is trimmed to five models and no longer extends public.** Private apps
  get OpenRouter's `deepseek/deepseek-v4.1-flash-1017` (now the private default, on
  OpenRouter's default price-weighted routing), the same model with `:nitro` (fastest
  providers first), NRP's `deepseek-v4-flash` and `gemma`, and DSE's `deepseek-nimbus`. The
  other OpenRouter models, the other NRP models and the automatic nimbus models leave the
  private list.

- **A model whose provider has no API key goes to its fallbacks** instead of a 500, as an
  unserved model does (#194). The response row's `fallback_from.error` is `"no API key"`.

- **Public token budgets raised 4-fold, to match private.** Per 4 hours of output: 4M per
  key, 1M per address, 1M per user (were 1M, 250k, 250k). On 2026-11-16 testing glen v4
  from one JupyterHub pod hit the 250k address limit (267k output tokens on NRP's
  deepseek-v4-flash) on both landscape-frontiers and wetlands-v2, which share that
  address. Every public-tier model is free (NRP or nimbus), so these limits only guard
  NRP's capacity against a runaway client.

- **Token budgets count output tokens over 4 hours.** A new `budgets.count` setting picks
  `"completion"` (output only) or `"total"` (the old behavior, and the default). The shipped
  config counts output over a 4-hour window (was all tokens over 24 hours). Public limits:
  1M per key, 250k per address, 250k per user; private limits are 4 times those. On
  2026-11-10 one person hit the old 3M per-address limit in 48 minutes with only 71k output
  tokens, because geo-agent resends the whole conversation on every call, and was then
  locked out for about a day. Output-only counters use new Redis keys, so old totals are
  never compared against the new limits.

- **The public tier now includes the DSE nimbus models `qwen` and `deepseek-nimbus`.**
  `qwen` is Qwen3.8-Flash-Next on `vllm-nimbus`. `deepseek-nimbus` is DeepSeek-V4-Flash-0731
  on `vllm-nimbus2` (new `nimbus2` provider). NRP is rate-limited, so clients can fall
  back to it. Both servers call the model `deepseek-v4-flash`, so the proxy renames it
  (see `model_aliases` below). The other DSE models stay out until their hosts are back: `gemma4`
  (gemma4-nimbus) times out and `qwen3-8` (vllm-cirrus) fails TLS as of 2026-11-10.
- **Docs say the cirrus deployment is parked** (#144), and that `schmidtdse` logs to its own bucket.
- **LOGGING.md documents the consolidation CronJobs and their watchdog** (#122): schedules, and
  what a new job needs for glen-ops' `log-consolidation-watch` to see it. Stale notes about
  history on NRP Ceph are corrected.
- **`sync-logs.sh` reads the bucket name from the Secret and syncs `schmidtdse`** with
  `LOGS_SECRET_NAMESPACE=schmidtdse`, to its own directory. It no longer falls back to the
  general NRP key, which would read the frozen Ceph copy.
- **Consolidation CronJobs read `LOG_BUCKET` and `LOG_S3_ENDPOINT`.** Unset, they behave as
  before (NRP Ceph `logs-open-llm-proxy`). They skip the rustfs mirror step when the logs
  already live on the mirror target.
- **The `biodiversity` logs move from NRP Ceph to rustfs** (#178). The proxy and the
  consolidation CronJobs use `rustfs-logs-write`, a key scoped to the one log bucket that
  also names the bucket and endpoint, instead of the general NRP key (`aws`), which was
  rotated on 2026-11-09. Both deployments now share this wiring, so the `schmidtdse`
  overlay no longer patches it. rustfs holds the only copy; history before 2026-08-16 is
  still only on Ceph.
- **`matrix-archiver` writes benchmark transcripts to the rustfs log bucket** with
  `rustfs-logs-write`, following the proxy logs (#178). Earlier archives stay on Ceph.

### Removed
- **The transitional `benchmark` tier alias.** It only extended `benchmark-free` so the
  `glen-benchmark` key's old `benchmark/` line kept working. Both deployments' keys files now
  use `benchmark-free/` and `benchmark-paid/`, so no key resolves to it.
- **`headless/`: the benchmark runner, matrix Jobs, question banks and `matrix-archiver`.**
  They moved to boettiger-lab/glen-benchmark on 2026-11-07, which now owns benchmarking.
- **`logs-mirror-raw-hourly` and the consolidation jobs' rustfs mirror step** (#178). They
  copied Ceph to rustfs; the logs now start on rustfs.
- **The direct Anthropic provider.** Unused since September; Claude stays reachable through
  OpenRouter (`anthropic/…`). The deployment no longer reads the `anthropic-api-key` Secret.

### Security
- **No public ingress.** The NRP proxy's Ingress was deleted on 2026-11-07 during the abuse
  response (#162) and stays off: apps call the in-cluster Service through their nginx, and
  Jobs call it directly. `ingress.yaml` moves to `archive/` with a header saying what must be
  true before it returns (keys for outside use, app keys refused on that Host, shared key
  revoked). The headless runner now defaults to `http://open-llm-proxy.biodiversity.svc.cluster.local:8002/v1`,
  so it works from cluster Jobs and fails fast from a laptop.
- **The shared `PROXY_KEY` drops to the public tier.** Every app glen-ops deploys now sends its own
  key (boettiger-lab/glen-ops#246). The shared key reaches NRP models only until it is revoked.
  Its remaining callers are utah-public-lands, roadless-rule and glen-benchmark matrix Jobs
  (boettiger-lab/glen-benchmark#114).

### Added
- **Daily token budgets and a deny-list (#168).**
  - Prompt + completion tokens are counted per key, per visitor address and per signed-in user
    over a rolling 24h window. Each is checked against its tier's limit in `config.json`
    `budgets`. Over budget gets a 429 with `Retry-After`.
  - Counters live in a small Redis (`redis.yaml`), shared by all 12 workers. If Redis errors,
    requests are allowed and the error is logged.
  - A deny-list ConfigMap (`open-llm-proxy-denylist`) blocks a key, address or user within about
    a minute, with no restart.
  - Rows gain `user`, a salted hash of `X-Forwarded-Email`.
- **Named client keys (#162).** Keys can be issued per app or per person as `name:key` lines
  in the `open-llm-proxy-client-keys` Secret, mounted at `PROXY_KEYS_FILE`. The proxy
  re-reads the file when it changes, so issuing or revoking a key needs no restart.
  `PROXY_KEYS_EXTRA` also accepts `name:key`. Every request and response row now carries
  `key_name`, never the key itself. The legacy `PROXY_KEY` is logged as `primary`.
- **Client address logging (#162).** `X-Real-IP` from the app's nginx is logged as
  `client_ip`, a salted hash by default (`CLIENT_IP_LOG`, `CLIENT_IP_SALT`). With no salt
  set, nothing is logged.

### Security
- **Public and private model tiers (#163).** `config.json` holds two curated lists, `tiers.public`
  (NRP models only, default `deepseek-v4-flash`) and `tiers.private` (those plus nimbus and the
  curated OpenRouter models). Each client key's tier comes from its `tier/name:key` prefix.
  - Unmarked keys are public. The shared `PROXY_KEY` stays private until the apps move off it.
  - A model outside the caller's tier gets a 403. `GET /v1/models` returns the tier's list with the
    default flagged, and no longer fetches upstream catalogs.
  - Request and response rows carry `tier`.
  - This replaces the per-model `allowed_providers` / `allowed_models` allow-list.
  - Before this change, anyone using a public app's `/api/llm/` relay could name any OpenRouter
    `vendor/model` (via the #154 fallback) or any direct `claude-*` model. The 2026-11-07 prober
    reached `openai/gpt-5.6-sol` and `claude-opus-4-8` that way.
- **No public API schema.** `/docs`, `/redoc` and `/openapi.json` are off.
- **Output-token cap on paid providers (#150).** `openrouter` and `anthropic` send
  `max_tokens: 32768` when the client sends none and clamp larger client values to 32,768.
  The real-traffic p99 is 9,730; everything above 32k was a runaway. NRP and nimbus are not
  capped, because vLLM rejects prompt + `max_tokens` beyond the model's context.

### Fixed
- **Voice recordings are not logged, and multimodal requests have request rows again
  (#207).** A user message whose content is a list (audio or images) made `log_request`
  throw in the scrubber, so the request row was dropped. Such content is now logged as its
  text with a placeholder per media part, and `input_audio` data is replaced by its format
  and size everywhere in the log, including full capture mode. So is the payload of any
  `data:audio/...` URL (an `audio_url` part). The 40 April 2026 request
  rows that held full recordings (up to 2.3 MB each) were purged from the rustfs copy of
  `consolidated/monthly/2026-04.parquet` and `sessions/monthly/2026-04.parquet` on
  2026-11-26, the recording replaced by `[audio removed]`.
- **Headless runs send the duckdb-mcp Bearer token.** Since 2026-11-07 the public MCP
  endpoints (`duckdb-mcp`, `dev-duckdb-mcp`, `experimental-duckdb-mcp`, `ca30x30-mcp`)
  return 401 without `Authorization: Bearer <token>` (SchmidtDSE/geo-query#453), so every
  matrix cell exited rc=1 within seconds. `run.js` now reads `MCP_AUTH_TOKEN` (or
  `config.mcp_auth_token`) and sends it as a Bearer header without logging it; a 401 exits
  3 with a clear message. `matrix-job.yaml` mounts the token from the `duckdb-mcp-auth`
  Secret (key `MCP_AUTH_TOKEN`, optional).

### Changed
- **Matrix Jobs run at the cluster's default priority and print each transcript as its
  cell finishes (#157).** `matrix-job.yaml` hard-coded `priorityClassName: opportunistic`
  and printed transcripts only after the whole run, so a preempted Job lost every cell it
  had finished (two benchmark Jobs on 2026-11-04, one after 60 minutes). The priority is
  now the new `PRIORITY_CLASS` variable of `run-matrix-k8s.sh`; empty (the default) omits
  the line. `run_matrix.sh` gains `EMIT_TRANSCRIPTS=1`, which the Job sets, to print each
  transcript under the same `----- <name>.json -----` marker right after its cell, and the
  end-of-run dump (and its `=== per-cell transcripts (json) ===` header) is gone, so each
  transcript still appears exactly once. New `SKIP_CELLS` (space-separated `qN__model__tK`
  names) reruns only the cells a stopped Job did not finish.
- **Namespaced `vendor/model` ids route to OpenRouter without a prefix list (#154).** An id
  containing `/` that matches no exact id or declared prefix now goes to the new
  `namespaced_default_provider` (default `openrouter`) instead of `default_provider` (`nrp`).
  NRP serves no slash-namespaced ids, so the old fallback sent every new OpenRouter vendor
  (`reflection/`, `meta/`, `google/`) to the wrong backend, where it failed or was scored
  under the wrong name. Bare ids still fall back to NRP; exact ids and declared prefixes
  still win. Without a namespaced fallback the id is a 400, never NRP. `GET /v1/models` now
  lists OpenRouter's whole catalog. Part of #142/#120.

### Added
- **Response log records the OpenRouter provider that served each call (`upstream_provider`).**
  OpenRouter routes one model id across many hosts (34 endpoints for GLM-5.2, with output
  prices from $1.68 to $10/M; 4 for MiMo-v2.6-pro), and its body names the one it picked.
  The log previously kept only our route (`provider: "openrouter"`), so cost and latency
  could not be broken down by host. Absent for NRP/nimbus and on errors.
- **`PER_RUN_TIMEOUT_SEC` is now settable for matrix Jobs (`headless/run-matrix-k8s.sh`).**
  The knob already existed in `run_matrix.sh` (default 900), but it was neither exported
  nor in the `envsubst` allowlist, so it could not be set from outside the pod: a caller
  passing `PER_RUN_TIMEOUT_SEC=1800` silently got 900 and had no way to tell except by
  reading `run-timeout=` in the Job log. It is now threaded through the export list, the
  allowlist, and the Job template's env block.

  This is the per-**cell** cap — one cell is a whole agent session (many LLM calls), not
  a single call. The per-**call** ceilings (`UPSTREAM_TIMEOUT_SECONDS`, the ingress
  timeouts, `--llm-timeout`; all 1200s) are a separate chain and are unaffected, so
  raising this does not require moving them in step. Motivated by a full-tier `qwen`
  (DSE-nimbus) benchmark in which 9 of 45 cells hit exactly 900s while completed cells
  had a median of 408s and a max of 891s — the distribution was being clipped, not
  converging.

### Changed
- **Proxy CPU request lowered 1000m → 950m so a replica fits strictly under 1 CPU.**
  Resource accounting is per *pod*, not per container: the `open-llm-proxy` container's
  1000m plus the `dns-cache` sidecar's 10m made every replica register as 1.01 CPU. The
  app request is now 950m (pod total 960m). Limits are unchanged (2000m app / 200m
  sidecar), so burst headroom is the same — only the scheduling/quota floor moves.
- **Per-call ceiling raised 10 min → 20 min across every hop this repo owns (#135).**
  The proxy's upstream budget was a hardcoded `httpx.AsyncClient(timeout=600.0)`, and the
  log corpus shows it was the hop that actually bit: **408 requests died at *exactly*
  ~600s** over 60 days — `nrp` 259, `nimbus` 143, `vllm-cirrus` 6 — all of them this
  timeout rather than the provider. It is now `UPSTREAM_TIMEOUT_SECONDS`, default **1200**.
  Only the `read` phase gets the long budget; connect/write/pool stay at 30s, because a
  20-minute TCP connect is a broken path, not a slow model.
  Raised to match, so the cap does not simply relocate: haproxy `timeout-server` /
  `timeout-client` in `ingress.yaml` (600s → 1200s), Traefik `responseHeaderTimeout` /
  `idleConnTimeout` / `readIdleTimeout` for the cirrus deployment (600s → 1200s), and the
  headless runner's `--llm-timeout` default (600s → 1200s). geo-agent's browser default
  stays 600s deliberately — it sits behind a 300s nginx sidecar and gains nothing.
  Two things this does **not** do. It does not give nimbus- or cirrus-backed models 20
  minutes: Traefik in `boettiger-lab/k8s` still cuts those at 600s
  (boettiger-lab/k8s#42). And it does not help the browser, which its sidecar caps at 300s
  (#82).
  Also worth recording, since it explains the corpus: httpx's `read` timeout bounds the
  wait for a *chunk*, not the whole response. A self-hosted vLLM emits nothing until it
  finishes, so the budget behaves as a hard total cap there — while OpenRouter's keepalive
  bytes keep resetting it, which is why OpenRouter is the *only* provider with logged
  successes past 600s (16 of them, out to 1775s).
  Dropped the stale claim in `ingress.yaml` that NRP's shared haproxy enforces a ~300s
  ceiling: there is no error cluster near 300s in 60 days of logs. Kept the caveat that
  `latency_ms` is proxy-side, so a logged 200 does not prove the client was still
  listening — which is why #82 stays open.

### Added
- **`PROXY_BRANCH` for matrix Jobs — test a runner change where matrix runs actually
  happen.** `matrix-job.yaml` cloned `open-llm-proxy` with no `--branch`, so the Job always
  ran `main` even though `APP_BRANCH` and `GEO_AGENT_BRANCH` were both pinnable. A change to
  the runner itself (`run.js`, `run_matrix.sh`, the vendored MCP client) therefore could not
  be exercised on the cluster before merging — which is exactly how the undici ceiling
  (#128) had to be verified against a local stub instead of the slow endpoint that exposed
  it. Defaults to `main`, so existing invocations are unchanged, and is recorded as
  `proxy_branch` in the `##BENCH-VERSIONS##` provenance line alongside `app_branch` and
  `geo_agent_branch` (additive — no downstream consumer key changes).

### Fixed
- **The `⚠️ Slow completion` warning no longer hardcodes a stale 300s, and its threshold
  is configurable (`SLOW_COMPLETION_WARN_SECONDS`, default 300).** The threshold
  (`_CLIENT_NGINX_READ_TIMEOUT_MS = 300_000`) and the value named in the printed message
  (a literal `"300s"` in the f-string) were independent, so changing one silently made the
  other lie. The number itself was already wrong: the comment asserted that callers sit
  behind a 300s `proxy_read_timeout` "(geo-agent-template configmap)" as though it were
  fleet-wide, but `ca-30x30`'s sidecar is **600s** — so the warning fired on turns that
  had not failed for anyone, which is the failure mode that makes a warning get ignored.
  There is no single correct value to substitute: the deadline is per-app (sidecar
  `proxy_read_timeout`), and geo-agent's browser also aborts on its own
  `llm_timeout_seconds` (600s default) regardless of the sidecar, so the effective
  deadline is the tighter of the two. The default stays at the tightest known sidecar so
  the warning over-reports rather than misses, and the message now renders the configured
  value. Wording softened from "the browser likely already received an nginx 502" to "the
  caller may already have given up" — `latency_ms` is proxy-side and never proved the
  client had stopped listening (a caveat that outlives #82, now closed). The `CancelledError`
  comment's bare "300s" is gone too. Parsed defensively (empty/blank/non-numeric fall back
  to 300s with a breadcrumb) because a knob that only decides whether a log line prints
  must not crash the proxy at import — `value: ""` is a routine manifest idiom and
  `float("")` raises. Not declared in any manifest, matching `UPSTREAM_TIMEOUT_SECONDS`.
  Covered by a test that drives a real completion past the threshold and asserts on
  captured stdout, verified by mutation: re-hardcoding either the literal or the threshold
  fails it.
- **Early-return rejections now log *which caller* was rejected.** `origin`, `client`,
  `session_id` and `request_id` were derived only after routing succeeded, but three
  rejections log a response row before that point — unroutable model, missing provider
  key, and the new streaming refusal — so every one of those rows carried
  `"origin": null`. Caught by grepping the live pod right after deploying the streaming
  rejection: the row was there, but anonymous, which defeats the reason it is logged at
  all ("who is asking for streaming?" needs the app, not just the model id). Identity is
  now resolved immediately after auth, ahead of all three. Fixes the pre-existing gap on
  the `unrouted` path too, so a model-id miss is attributable to the app that sent it.
- **headless: undici's 300s `headersTimeout` no longer caps a slow LLM call (#128).**
  Node's `fetch` is undici, and undici enforces its own `headersTimeout` (default **300s**)
  that `AbortSignal` does not override. The runner posts *non-streaming* completions, so no
  response headers arrive until generation finishes — making 300s an undeclared ceiling on
  total per-call wall time, well under `--llm-timeout`'s 600s default. Worse, it failed into
  the wrong error class: undici raises a bare `fetch failed`, geo-agent's
  `Agent._attemptLLMCall` reads that as a transient *network* error and retries on the tight
  90s floor rather than the full budget — re-entering the #61 pathology by another route, so
  a legitimately-slow call crashed the run and a matrix cell was lost to what looked like a
  network blip. `run.js` now installs an undici dispatcher with `headersTimeout`/`bodyTimeout`
  of `0`, leaving the agent's own budget (and the wrapper's `AbortSignal` backstop) as the
  only deadlines; `connectTimeout` stays at 30s, since a TCP connect that never completes is
  a real stall rather than slow generation. The startup banner now reports the effective
  ceiling (`undici_headers_timeout=disabled`) and warns loudly if the install did not take,
  so a future undici/Node change is visible instead of silently restoring the cap. Adds
  `undici` to `headless/package.json` (Node embeds it, but the bare specifier is not
  importable without it; zero transitive deps). Verified end-to-end on Node 22 and 24 — the
  matrix Job image — including that npm-undici's `setGlobalDispatcher` does govern Node's
  global `fetch` despite being a separate module instance (they rendezvous on the
  `undici.globalDispatcher.1` global symbol). Next ceiling up for cirrus-routed runs remains
  Traefik's `responseHeaderTimeout: 600s`; streaming (#129) removes the whole class.
- **`check-drift.sh` no longer reports permanent drift, and its remedy no longer breaks
  the runner.** geo-agent moved `mcp-client.js` to a *pre-bundled* SDK imported by
  relative path (`./vendor/mcp-sdk.js`, geo-agent#343/#346) because the app is served
  straight from jsDelivr with no bundler and a static import of an unreachable ESM host
  white-screens it. The headless copy must keep bare specifiers so they resolve against
  `headless/node_modules`. The check diffed the two files verbatim, so it reported DRIFT
  on **every** run forever — and the re-vendor command it printed would have copied
  upstream's relative import into a package with no `vendor/` directory, breaking the
  runner outright. A permanently-red detector is worse than none: it trains you to ignore
  it, so a *real* transport change would have gone unnoticed.
  Both sides are now normalized before diffing — the SDK import, and any comment block
  attached to it, collapses to a marker — and the **set of symbols** imported from the SDK
  is compared separately, so only the module *path* may diverge. Adds
  `npm run check-drift -- --revendor`, which rebuilds the vendored copy from upstream
  while keeping our import lines, replacing the footgun command. `GEO_AGENT_DIR` is now
  honored, matching `run.js`.
  Verified by mutation: an upstream timeout change, a new non-SDK import, a new SDK
  symbol, and a new method each still fail the check; upstream merely rewording its
  import comment passes; and `--revendor` output keeps the bare specifiers, picks up the
  upstream change, converges to in-sync, and imports cleanly in Node.
- **`stream: true` is rejected with a 400 instead of being silently ignored (#129).**
  `ChatRequest` had no `stream` field and Pydantic's default is `extra="ignore"`, so the
  field was dropped and the client got **HTTP 200 carrying a non-streaming body** — which
  an SSE-expecting OpenAI client cannot parse, making a server-side limitation look like a
  client bug. The proxy is deliberately non-streaming (it buffers each completion to log
  the request/response pair, repair leaked tool-call dialect, and account tokens from the
  finished body), so `stream` is now declared purely to be refused, with a message that
  says what to do instead. Logged against a synthetic `streaming-unsupported` provider —
  the same trick already used for unrouted models — because the rejection happens before
  `log_request`, and "who is asking for streaming?" was otherwise unanswerable from the
  corpus. `stream: false` and an absent field are unaffected, and `stream` is never
  forwarded upstream either way.
  Scoping note for #129, which proposed streaming for the headless runner: geo-agent has
  **no** SSE consumer anywhere in `app/` (the browser `Agent` awaits a complete response),
  so streaming would have *introduced* a fidelity gap between headless and production
  rather than closing one, and it cannot be reached from the runner at all while the proxy
  buffers. Streaming the proxy would mean reconstructing every log record from deltas —
  rejected as a change to the primary analysis artifact. The per-call latency exposure
  #129 documents is real and stays open; #128 removed the transport ceiling that was
  making it fail in the wrong error class.

### Changed
- **`qwen3-cirrus` provider becomes `vllm-cirrus`, now serving `qwen3-8` (Qwen3.8 27B).**
  The self-hosted cirrus vLLM host was re-pointed: `qwen3-cirrus.carlboettiger.info` no
  longer resolves at all (so the `qwen3-6` id had been dead, failing at DNS rather than
  with a useful error), and the endpoint now lives at `vllm-cirrus.carlboettiger.info`
  serving model id `qwen3-8` under the *same* `NIMBUS_API_KEY`. Renamed the provider key
  to the host rather than to a model, since this endpoint has now changed its weights
  twice while the host stayed put — naming it `qwen3-N` guaranteed a rename per swap, and
  the provider name is what lands in the `provider` log column. Kept
  `thinking_models: {"qwen3-8": "enable_thinking"}` (Qwen3 honors the toggle) and an empty
  `model_prefixes`, so the exact id `qwen3-8` wins over any vendor prefix and NRP's
  `qwen3`/`qwen3-small` are untouched. Requires a pod restart to take effect (`config.json`
  is git-synced at pod start).

### Added
- **Per-session rollup tier — cross-app/cross-model stats as one `GROUP BY` (#51).**
  New `session-rollup/{daily,monthly}/` Parquet tier, one row per session, built by the
  same CronJobs that build the turn view and mirrored to rustfs alongside it. Carries
  `turns`, `tool_calls_total`, token sums, `cost_usd`, `llm_ms_total`, `wall_clock_s`,
  `status` (`ok`/`timeout`/`error`/`budget_capped`/`incomplete`), `final_answer`, `app`/`run_tag`
  parsed from the origin. Answers "across apps and models, how many LLM calls did each
  question take, how long, how much did it cost, did it complete?" directly — the
  aggregation every benchmark previously hand-rolled in its own `build_report.py`. No new
  capture: it is a `GROUP BY session_key` over `sessions/**`, so it derives entirely from
  what is already logged, and both tiers backfill existing days.
  Four things the raw aggregate would have got quietly wrong, handled explicitly:
  **(0)** a final turn with no response row has a NULL error and so reads as success,
  when it is the opposite — request logged, nothing ever returned; `status = 'incomplete'`
  is tested before `ok` and catches 259 sessions, ~5% of the previously-`ok` set, 95% of
  them real rather than synthetic-key artifacts, with `unanswered_turns` exposing the
  same failure mid-session;
  **(1)** sessions with no `session_id` share an `anon:<hash>` key that merges every
  repeat of a question — one such pseudo-session spanned 15 days — so `session_key_synthetic`
  flags them for filtering rather than letting them skew averages; **(2)** only OpenRouter
  reports a per-call cost, so `cost_usd` is `NULL` rather than `0` when nothing reported one,
  and `cost_turns` gives the coverage; **(3)** the monthly tier rebuilds from the month-wide
  turn view instead of concatenating daily rollups, which would double-count the sessions
  that cross UTC midnight (2,037 → 2,014 rows on 2026-08, turn and token totals unchanged).
  Integer aggregates are pinned to `BIGINT` — `SUM()` widens to HUGEINT, which Parquet can
  only store as `DOUBLE` — so the tier keeps one stable schema. The builder fills any column
  a legacy turn view predates (e.g. `user_message_this_turn`, #89) with `NULL` instead of
  failing the backfill on a binder error.
- **Hourly raw-JSONL mirror — log reading no longer needs the NRP key at all (#124).**
  New `logs-mirror-raw-hourly` CronJob copies *today's* `YYYY-MM-DD/` prefix to the
  rustfs mirror every hour, cutting the scoped-credential lag from **3–27h to ≤1h**
  (measured 7 min on the first run). Consolidation *structurally* excludes the current
  day (`d != today`), so an event only reached the mirror at 03:00 the next day — ~3h
  for something logged at 23:59, ~27h at 00:00, ~15h on average — and everything inside
  that window still required the one NRP credential, which carries read/write/delete on
  every NRP bucket. Running consolidation more often would **not** have helped: the
  current day is excluded by construction, not by cadence. Kept a separate CronJob
  rather than a step in the daily job, since it runs 24× more often and a failure here
  must not wedge consolidation or the rollup mirror. It owns the raw tier in the mirror
  end to end, pruning a day's raw once both its rollups are confirmed mirrored, so the
  mirror does not grow ~21 MiB / ~1,500 objects a day forever.
- **Thinking toggle for `qwen3-small` and `qwen3-4bit` (#105 follow-up).** Both honor
  `chat_template_kwargs: {"enable_thinking": false}` at the endpoint, but had no
  `thinking_models` entry — so a client's `enable_thinking` flag was silently dropped
  (`thinking_models.get(model)` missed and the proxy only logged an info line). Probed
  every NRP model that lacked an entry; results now pinned in a test:
  `qwen3-small`/`qwen3-4bit` honor `enable_thinking` (entries added); `gemma-small`,
  `gemma4-small` and `gemma4-12b` emit no `reasoning` at any setting, so there is
  nothing to toggle; `gpt-oss` and `minimax-m2` reason unconditionally and ignore both
  boolean dialects — `gpt-oss` takes an OpenAI-style `reasoning_effort` *level*, which
  the boolean `thinking_models` map cannot express. Verified end-to-end through the
  deployed proxy that `deepseek-v4-flash` now toggles as intended.
- **Declare every model NRP actually serves, including `deepseek-v4-flash` (#105).**
  `nrp.models` listed 7 ids while `ellm.nrp-nautilus.io/v1/models` serves 14. The
  undeclared ones still reached NRP, but only incidentally — `gemma4-small`,
  `gemma4-12b`, `gemma-small`, `qwen3-small`, `qwen3-4bit` and `qwen3-embedding` rode
  the broad `gemma`/`qwen3` prefixes, and `deepseek-v4-flash` matched nothing at all,
  landing on the `⚠️ Unknown model` fallback (log noise on every request, and one
  prefix edit away from silently rerouting: OpenRouter already carries `deepseek/`).
  All 14 are now declared explicitly, so the list describes what the provider serves
  and each routes by intent rather than by luck. Routing is unchanged for every model
  — the new entries are exact matches for ids that already resolved to NRP.
  `deepseek-v4-flash` also gains a `thinking_models` entry using the **`thinking`**
  dialect (as `kimi` does, not `qwen3`'s `enable_thinking`, which it ignores), so its
  reasoning can actually be toggled. Prefix matching remains provider-declaration-ordered;
  the `gemma4-nimbus` / `qwen3-cirrus` shadowing noted in #105 is left as-is.
- **Second deployment on the self-hosted k3s cluster (cirrus):
  `https://llm-proxy.carlboettiger.info`.** Manifests in `cirrus/` (namespace
  `llm-proxy`), documented in [cirrus/README.md](cirrus/README.md).
  **Config-only and NRP-inert:** it runs this repo's unmodified `llm_proxy.py`
  from `main`, and adds no file the NRP deployment reads — no application code,
  no `config.json` change, no CronJob change. Everything cirrus-specific is
  deployment config:
  - **Providers: OpenRouter + DSE-nimbus (`qwen`) only**, from a ConfigMap
    mounted over `/app/config.json` in the pod. No NRP ELLM, no Anthropic direct.
  - **Logs to the in-cluster MinIO mirror** (`minio-svc.minio.svc.cluster.local:9000`,
    bucket `logs-open-llm-proxy`), via the existing `LOG_BUCKET` /
    `AWS_S3_ENDPOINT_URL` env vars and a MinIO service account scoped to that
    bucket — not the MinIO root user. **Raw JSONL tier only:** the Parquet rollup
    and `sessions/**` view live inside the NRP CronJob manifests and can't be
    reused without extracting them, which would touch NRP. Deferred.
  - **Traefik replaces HAProxy** for ingress: CORS and the 600s backend timeouts
    become `Middleware` / `ServersTransport` CRDs (`cirrus/middleware.yaml`), with
    cert-manager + external-dns provisioning TLS and the A record.
  - No dns-cache sidecar / `dnsPolicy: None` (that works around NRP CoreDNS
    flakiness, #28); pinned to the `cirrus` node, where MinIO and Traefik live.
  - Known limitation, inherent to staying config-only: an unrouted model id
    returns `500` rather than a useful `400`, because
    `get_provider_for_model`'s fallback is a hard-coded `PROVIDERS["nrp"]` and
    cirrus has no `nrp` provider. Correct model ids are unaffected.

- **Route OpenRouter floating aliases (`~…`).** OpenRouter publishes always-latest
  aliases whose model id carries a literal leading tilde — e.g.
  `~deepseek/deepseek-v4-flash-latest` (canonical slug identical), as distinct from
  the pinned `deepseek/deepseek-v4-flash-0731`. Because `get_provider_for_model`
  matches by `str.startswith`, such an id matched *no* vendor prefix and silently
  fell back to NRP, which does not serve it. Added `~` to the OpenRouter prefix
  allowlist (`config.json` plus the in-code default), so any floating alias routes
  to OpenRouter. No other provider's model ids begin with `~`, so the broad prefix
  is unambiguous.

- **Log `user_message_this_turn` — the actual per-turn prompt (#89).** `session_id`
  persists across a whole browsing day, and `user_question` only ever held the
  *first* user message of the session, repeated verbatim on every subsequent turn —
  so distinct mid-session requests were uncountable and the follow-up prompt that
  triggered a given turn was unrecoverable from the logs (you had to reverse-engineer
  intent from tool calls). `log_request` now also captures the **last** user message
  as `user_message_this_turn`, alongside the unchanged `user_question` opener. The
  field is flattened to a typed column in the daily/monthly consolidated Parquet and
  surfaced per-turn in the session view, so "read the real sequence of what the user
  asked" is `SELECT turn_idx, user_message_this_turn … ORDER BY turn_idx`. Captured in
  the default `summary` mode (no need for `LOG_CAPTURE_MODE=full`). Back-compat: the
  reflatten schema-upgrade pass re-flattens existing consolidated files to add the
  column (`null` for pre-#89 records, whose raw `entry` never held it), keeping
  `consolidated/**` on one schema; the guard sentinel moved from `model` to
  `user_message_this_turn` so the upgrade re-triggers.
- **Print a `##BENCH-VERSIONS##` line from the headless matrix Job.** After the Job
  clones open-llm-proxy + geo-agent + the app repo, it now emits a single grep-able
  line with the exact geo-agent / app / proxy git SHAs (from the shallow clones), the
  app repo, both branches, and the app config's `mcp_url`. Lets downstream benchmark
  tooling (`boettiger-lab/geo-agent-benchmark`, olp#91) capture a reproducible
  `versions` block per run instead of guessing which stack a score was measured under.
  Purely additive logging — does not affect the matrix run.
- **Route the `deepseek/` OpenRouter family.** Added `deepseek/` to the OpenRouter
  provider's prefix allowlist so `deepseek/deepseek-v4-flash` (and other
  `deepseek/…` models) route instead of silently falling back to NRP. Enables the
  fleet-wide "DeepSeek V4 Flash (OpenRouter)" picker option.

### Added
- **`GET /v1/models` — the proxy answers what it can route (#111).** Model ids churn and
  every copy of the list goes stale independently: `config.json` (now emptied, #110), each
  app's picker, the benchmark harness. Providers already enumerate themselves, so the
  proxy now asks them and reports the union, OpenAI-shaped, annotated by provider.
  The discovered set is **filtered through `get_provider_for_model` itself**, so the
  listing cannot drift from routing — an id is advertised under a provider only if a real
  request would go there. That also narrows a provider's much larger catalog to what this
  deployment actually serves (OpenRouter returns 414 ids; 264 are routable here).
  Unreachable providers degrade rather than vanish, keeping last-known-good ids or falling
  back to declared config, with `status` reporting `ok`/`stale`/`declared` — verified live
  against `gemma4-nimbus` and `qwen3-cirrus`, both 503 at the time. Anthropic needs
  `x-api-key` plus a version header (its OpenAI-compat path answers `Invalid bearer
  token`), so per-provider `models_auth` / `models_endpoint` overrides are supported.
  Cached for `MODELS_CACHE_TTL` (default 300s), `?refresh=true` to force. Requires the
  proxy key, like the chat endpoint. Live result: nrp 14, openrouter 264, anthropic 10
  (including `claude-opus-5`/`claude-sonnet-5` — the very ids the old pinned config had
  gone stale on), nimbus 1, two degraded — 291 routable total.
  This restores the typo detection #110 gave up, lets apps stop hardcoding lists, and
  makes deployment differences visible, which is what the cirrus failover story needs.

### Added
- **Guardrails against a silent one-sided logging outage (#39, follow-up to #37).** In #37
  a variable-shadowing bug made `log_response` throw inside `@_never_raises`, so every
  response was dropped from S3 for hours while requests logged normally — no request
  failed, nothing alerted, and the corpus just quietly went lopsided. Two signals now
  surface that class of failure. **(1) Request:response balance:** each flush window the
  proxy compares how many request and response entries actually reached the buffer, and
  prints a `🚨 Logging imbalance` line when the ratio falls below `LOG_RATIO_FLOOR`
  (default 0.5) with at least `LOG_RATIO_MIN_REQUESTS` (default 20) requests — the volume
  floor stops a single turn straddling a window boundary from tripping it. Counting is
  done in `_emit`, where an entry actually lands in the buffer, *not* on entry to the log
  functions: a `log_response` that throws must go uncounted, or the check would mask the
  very failure it exists to catch. **(2) Swallowed logging exceptions** are now counted
  per function and escalate at 10/100/1000 occurrences, so a systematic fault can't hide
  among one-off serialization edge cases. Both are exposed under a new `logging` key on
  `/health` (last window, imbalance count, swallowed totals, buffer depth).
  `/health`'s `status` is deliberately **unchanged** by all of this — it backs the
  liveness, readiness *and* startup probes, and a logging fault must never restart or
  de-rotate a pod that is serving fine. `log_request`/`log_response` also now share a
  single `_log()` print+buffer path so the two sides can't drift (tidiness; it would not
  have prevented #37, which was a call-site bug). Verified by reproducing #37's shape
  through `proxy_chat` with a mocked upstream — 25 served requests, zero logged responses,
  alarm fires — and by mutation-testing the guard: disabling the alarm fails the suite.

### Changed
- **Routing declares exact ids and prefixes separately; NRP's model list is gone (#110).**
  `models` entries used to do double duty — every bare id also acted as a prefix. That was
  subtle and actively dangerous: nimbus declaring the exact id `qwen` silently claimed
  `qwen3`, `qwen3-small`, `qwen3-4bit` and `qwen3-embedding` as well, and the *only* thing
  preventing it was NRP listing each of those explicitly so the exact pass matched first.
  The "redundant" NRP entries were load-bearing as accidental shields, and deleting them —
  the obvious simplification — would have moved four production models to a different
  backend serving different weights under the requested id, with no error anywhere.
  Providers now declare `models` (exact ids) and `model_prefixes` (families) separately;
  exact still beats prefix. With that split safe, `nrp.models` drops from 14 entries to
  **none** (every id reaches NRP via `default_provider`, so a new NRP model needs no PR),
  OpenRouter's 11 vendor prefixes move to `model_prefixes` where they belong, and
  Anthropic's three pinned ids are deleted in favor of the `claude-` prefix already beside
  them — which would have routed `claude-sonnet-5` on release day instead of going stale.
  Config churn was the point: most of this file's history is model-list edits.
  A provider that omits `model_prefixes` keeps the old double-duty behavior, so cirrus's
  ConfigMap and any third-party config are unaffected (verified). The per-request
  `⚠️  Unknown model` line is gone — with `nrp.models` empty it would fire on essentially
  all production traffic. That does give up local typo detection; `GET /v1/models` (#111)
  is the intended fix, not a log line. Verified by diffing resolved providers for 54 ids
  against `origin/main`: exactly one changed, `qwenx` (a hypothetical unlisted id) from
  nimbus to nrp — which is the hazard being removed, not a regression.

### Changed
- **Log reads no longer need a privileged credential (#113).** `./sync-logs.sh` defaulted
  to rclone's `nrp:` remote — the single NRP credential, carrying read/write/delete on
  *every* NRP bucket — for a read-only task against one bucket of a few MiB. It now reads
  the rustfs mirror with a Get/List-only, single-bucket key, resolving it from
  `$LOGS_READ_KEY`/`$LOGS_READ_SECRET`, else from the `rustfs-logs-read` Secret via
  `kubectl` (so the value never lands in a dotfile or shell history), else falling back to
  `nrp:` with a warning naming what that key can do. The direct-S3 snippet in LOGGING.md,
  the AGENTS.md pointer, and the `geo-agent-training` skill all switch to the scoped key
  too. `LOG_S3_KEY`/`LOG_S3_SECRET` are now needed only for reaching the NRP source
  directly — chiefly *today's* raw JSONL, which the mirror deliberately does not carry
  (documented, with `kubectl` as the sub-minute path). Verified end to end against the
  live mirror: 36 objects / 63 MB synced with the read-only key and 38,632 session-view
  turns queryable from the local copy; the same key is refused on write.

### Fixed
- **Orphaned raw JSONL is now swept (#124).** Raw chunks were deleted only inline by the
  consolidate path, once both rollups verified. Any day that reached its rollups another
  way kept its raw JSONL *forever*: it lands in `existing`, so it can never re-enter
  `to_do`, and nothing revisited it. The session-view backfill loop is exactly such a
  path, so the 2026-08 OOM incident stranded 2026-08-07/08/12 — **2,944 objects, 41.8 MiB,
  65% of every raw object in the bucket**, for days whose rollups had been complete for a
  week. Fixed as a sweep over the raw tier rather than a delete bolted onto the backfill
  loop: a backfill-local fix would stop new orphans but never clear existing ones, since a
  day drops out of `backfill_sessions` as soon as it has a session view — the stranded days
  would have stayed stranded. Sweeping actual state is self-healing and indifferent to how
  a day was orphaned. Same verify-before-destroy rule as the rest of the pipeline (both
  rollups confirmed present; today never touched). Verified live: swept all three days,
  820 + 1341 + 783 chunks.
- **Daily consolidation had been failing for 9 days (OOM), wedged on one day.** Last
  success 2026-08-07; every run since died with
  `OutOfMemoryException: failed to allocate 256.0 KiB (819.0 MiB/819.1 MiB used)` inside
  `build_session_view`, backfilling `2026-08-07`. Self-perpetuating: the day failed, kept
  its place on the backfill list, and re-broke the job nightly. `threads=2` and
  `preserve_insertion_order=false` were already set, so the easy mitigations were spent.
  These are CronJobs, not persistent pods, so the 2Gi ceiling for long-lived workloads
  doesn't apply: daily 1Gi → 4Gi (DuckDB capped at 3GB), monthly 2Gi → 6Gi (capped at
  4GB), both with `temp_directory` set so DuckDB can spill and an `ephemeral-storage`
  request to back it. Headroom is the primary fix — on a session-view-shaped build,
  spilling turned failure into success at 500MB–1GB but not at 200MB, since DuckDB does
  not spill every operator. The monthly job is raised too although it has not failed yet:
  it runs the same code over a whole month, so it is strictly more exposed, and its next
  run (2026-09-02) rolls up an August containing the heavy benchmark sweeps.
  The backfill loop now isolates each day — one oversized day is recorded and skipped so
  the reflatten pass and the rustfs mirror still run — and the job raises at the end with
  the failed days, so it stays loud instead of silently tolerating the gap.
  Missing session views for `2026-08-07`, `08` and `12` should rebuild on the next run.

### Added
- **Mirror `consolidated/**` and `sessions/**` to rustfs from the consolidation CronJobs
  (#116).** Log analysis has required the single NRP credential, which carries
  read/write/delete on *every* NRP bucket, for a read-only task against one bucket of a
  few MiB (#113). `geo-agent-ops` has minted a scoped pair — `logs-open-llm-proxy-reader`
  (Get/List only) and `…-writer` (plus object Put/Delete, no bucket create/delete) — but
  the rustfs bucket was empty, so the reader was useless. Both CronJobs now copy the
  query-ready tiers there after the tiers are written and verified. Credentials come from
  the `rustfs-logs-write` Secret under **`RUSTFS_*`** names, deliberately not `AWS_*`:
  those are already bound to the `aws` secret for the NRP source, and reusing them would
  clobber the source credential and break the job before it mirrored anything. All four
  bindings are `optional: true`, so a cluster without the Secret still consolidates and
  reports the mirror skipped. Copy-only, never delete — an accidental source deletion
  must not propagate; re-copies when the source `LastModified` or size changes, which is
  what catches the in-place rewrites the reflatten pass performs (size alone is not a
  witness). Runs last so a mirror failure cannot cost the consolidation work, but it does
  fail the Job, because a mirror that quietly stops is a stale mirror nobody notices.
  NRP Ceph stays the system of record: rustfs shares the same rook Ceph, so this is a
  convenience copy, not a second failure domain. Consumer-side retarget of `sync-logs.sh`
  stays in #113 and deliberately does **not** land until the mirror is confirmed non-empty.

### Fixed
- **`geo-agent-training` skill: log collection was broken and over-privileged.** Its
  Step 1 selector was `app=llm-proxy`, which matches **no pods** — the label is
  `app=open-llm-proxy` — so an agent following the skill collected zero proxy logs and
  could conclude an app had no traffic. It then described a log schema three field-
  generations stale (`user_message`, since replaced by `user_question` +
  `user_message_this_turn`, #89) and listed "no `request_id`" and "responses lack
  `origin`" as known limitations, both fixed long ago (#1, #2, closed). For history it
  reached for `rclone copy nrp:logs-wetlands/` — the wrong bucket, via the broad NRP
  credential (#113). Rewritten around `./sync-logs.sh` and the `sessions/**` view, with
  the correct label, the current field list, and the credential warning. Skill 2.0 → 2.1.
- **LOGGING.md wrongly described the log-read keys as scoped (#113).** The direct-S3
  section said `LOG_S3_KEY`/`LOG_S3_SECRET` were "scoped keys for this bucket — distinct
  from your general NRP credentials." There is exactly **one** credential for NRP bucket
  access, so they are that credential: read/write/delete across every NRP bucket. The
  claim was wrong in the dangerous direction — it made an over-broad key look already
  contained, so handing it to an agent for a read-only log query looked safe. Both
  LOGGING.md and AGENTS.md now state the real scope and steer to `./sync-logs.sh`, whose
  local copy needs no secret at query time. Read-only single-bucket access is tracked in
  #113, with the rustfs mirror/mint half in `geo-agent-ops#117`.
- **Configurable `default_provider`; unroutable models get a 400, not a 500.** The
  fallback for a model id matching no provider entry was a hard-coded
  `return "nrp", PROVIDERS["nrp"]`. On NRP that is load-bearing — most of `nrp.models`
  is redundant with it, and undeclared-but-live ids have always arrived this way. On a
  deployment that doesn't serve NRP it was a latent `KeyError` *inside the request
  handler*: an opaque 500 with no body, which is what the cirrus deployment returns
  today for every bare NRP model id. The fallback is now the optional top-level
  `default_provider` key (absent → `"nrp"`, so NRP behavior is untouched), and a
  deployment with no usable default raises a typed `UnknownModelError` that the handler
  renders as a **400 listing what this deployment actually serves**, logged against a
  synthetic `unrouted` provider so the miss is visible. A `default_provider` naming an
  unconfigured provider degrades to that same 400 path with a startup note rather than
  failing at request time — which is also how a cirrus-style config (no `nrp` provider,
  no `default_provider`) now behaves, so it needs no config change to stop 500ing.
  Verified no behavior change on NRP by diffing resolved providers for all 37 ids in
  `config.json` plus unknown/empty/floating-alias cases against `origin/main`: identical.
- **Fail a matrix Job that can't establish its own provenance, and emit the versions
  line twice (#103).** A 7-Job full-tier sweep on 2026-08-01 emitted **zero**
  `##BENCH-VERSIONS##` lines, so 130 graded cells were published to the benchmark store
  with `{"geo_agent": null, "proxy": null, "app_config_sha": null}` — permanently
  unreproducible, because the SHAs can only be read from the shallow clones the Job
  made and those are long gone. Nothing anywhere raised. `matrix-job.yaml` now builds
  the line into `$BENCH_VERSIONS`, checks that each of `geo_agent`/`app_sha`/`proxy_sha`
  resolved to something other than empty-or-`unknown`, and on failure prints a
  `##BENCH-VERSIONS-MISSING##` marker naming the unresolved fields and **exits 1** —
  before `npm ci`, so an unreproducible benchmark costs nothing instead of a full
  matrix. This is the last point in the Job that can still see the clones. The line is
  also echoed a second time in the trailer beside `summary.tsv` (and before `exit $rc`,
  so a failed matrix still carries it), leaving provenance recoverable from a truncated
  or rotated log. An empty `mcp_url` warns but does not fail.

  The line now also records **which MCP build the run actually hit**, closing the last
  provenance gap: `mcp_url` is stable across MCP upgrades, so two runs with identical
  versions blocks could have queried different servers. The Job GETs `<mcp_root>/version`
  — public and auth-exempt on mcp-data-server (mcp-data-server#221) — and adds
  `mcp_server` (e.g. `mcp-data-server v0.8.15`) and `mcp_git_sha` (the running image's
  full git SHA). This resolves for any head (NRP, dev, cirrus, a mirror) with no cluster
  access or RBAC, and reports what actually *serves*, unlike a pod `imageID`, which reads
  stale on disrupted-node orphans (mcp-data-server#383). It replaces the hand-passed
  `--mcp-server 'mcp-data-server v0.8.10'`, which was exactly the kind of thing that goes
  stale. Deliberately non-fatal — it is a network call to a third party, so a transient
  failure records the explicit string `unknown` and warns rather than burning a 130-cell
  matrix. `mcp_server` fills a key `collect_run.py` already reads (falling back to it when
  `--mcp-server` is absent), and every pre-existing key is byte-identical, so nothing
  downstream needs changing; verified against that parser, including the twice-emitted
  line, which it dedupes idempotently. Root cause of the 08-01 silence itself is still
  open — this makes a recurrence loud rather than silent.
- **LOGGING.md: `get_schema` *does* reach the MCP server (#63).** The session-
  reconstruction note claimed `list_datasets` and `get_schema` are both local geo-agent
  tools whose calls "never reach the MCP server." True of `list_datasets`, wrong of
  `get_schema`: its `execute()` delegates to the MCP `get_stac_details` tool, forwarding
  the cached STAC collection inline (`geo-agent/app/map-tools.js`). Because the proxy
  logs the name the *LLM* called and the delegated request never passes through here,
  anyone counting MCP tool load from these logs undercounts `get_stac_details` badly —
  in the June 2026 corpus, 339 direct calls versus ~3,255 actual, the #2 MCP tool. The
  note now distinguishes local-only from local-delegate and says to attribute every
  `get_schema` call to `get_stac_details` when estimating server load.
- **Log client-disconnect / cancelled requests so the caller-facing nginx 502s stop
  being invisible here.** Every geo-agent app fronts this proxy with an nginx sidecar
  whose `proxy_read_timeout` is 300s (`geo-agent-template` configmap). Because the proxy
  calls upstream **non-streaming**, zero bytes flow until the whole completion is
  buffered, so any turn slower than 300s makes nginx return a `nginx/1.29.6` **502** to
  the browser — while the proxy itself either (a) eventually succeeds and logs a slow
  **200**, (b) times out at 600s and logs a **504**, or (c) is cancelled by uvicorn when
  nginx drops the connection. Case (c) raised `asyncio.CancelledError`, which is a
  `BaseException` and so slipped past the handler's `except Exception` — the request
  left only a pre-flight request row and no response/error row, which is why the 502s
  were unobservable from the proxy logs. The chat handler now catches
  `asyncio.CancelledError`, logs a response row with
  `error="Client disconnected/cancelled after …ms (upstream still pending)"`, and
  re-raises; and the success path prints a greppable `⚠️  Slow completion` marker when
  `latency_ms > 300000` (case (a) — a logged 200 the user actually saw as a 502).
  Visibility only — this does not change the request path or claim a root cause; it
  makes the currently-invisible cut requests observable so the mechanism (why the
  caller sees a 502, not a 504) can be pinned down from real data. See #82.
- **Strip leaked `<arg_key>`/`<arg_value>` (GLM) and `<parameter=…>` (qwen) tool-call
  arg dialect from responses (#85).** Some open-weight backends (`z-ai/glm-5.2`, the
  qwen family) intermittently fail to decode their own tool-call argument encoding,
  leaving raw markup inside the structured `arguments` a well-formed native
  `tool_calls` entry returns — e.g. a `value_stats` value arriving as
  `<arg_key>value_stats</arg_key> <arg_value>{…}</arg_value>` instead of the parsed
  object. The proxy now normalizes both the value-level leak (dialect inside one value
  of an otherwise-valid JSON object) and the whole-string leak (the entire `arguments`
  is raw dialect) in `_normalize_response_tool_calls`, applied to each successful
  response *before* it is returned or logged, so no downstream consumer (client or log)
  ever sees the markup. Fully defensive — any parse failure leaves the value untouched.
  The repair count is recorded as `tool_call_dialect_repaired` on the response log so
  the leak rate stays measurable. Durable server-side fix for the leak class that
  geo-agent#276 was defending against client-side.

### Added
- **Multi-key client auth — accept more than one `PROXY_KEY` so eval/dev keys are
  independently revocable.** New `PROXY_KEYS_EXTRA` env (comma-separated, wired from
  `open-llm-proxy-secrets`/`proxy-keys-extra`, `optional: true`) is folded into the
  accepted-key set alongside the primary `PROXY_KEY`; the auth check is now a set
  membership test. Backward compatible — with `PROXY_KEYS_EXTRA` unset the accepted
  set is exactly `{PROXY_KEY}`. Revoke a key by removing it from the secret value and
  restarting. Deliberately minimal: no per-key rate limits or attribution (we are not
  reinventing LiteLLM) — provider-side spend caps remain the enforcement point. Lets
  group members run the headless eval locally with a disposable key instead of the
  shared production key. Covered by `test_compute_valid_keys_multi_and_backward_compat`.
- **Baseline golden set: 4 new ca-30x30 regression questions (#40 grow-on-fix) —
  3 answer-mode + 1 clarify-mode.** Operator-verified gold + authoritative SQL +
  `trap` tags for the failures found in the 2026-07-10 proxy-log analysis of the
  ca-30x30 app (DSE-nimbus `qwen`):
  (answer) `% of California conserved` — pins the denominator to the source ecoregion
  polygon area (101.5M ac → 26.1%), trap `ca-denominator-ecoregion-source-area`;
  (answer) `CWHR13 habitat breakdown` — correct `whr13num` legend + fractional-hex area,
  traps `cwhr-code-name-from-schema-not-memory`, `cwhr13-use-fractional-hex-not-mode`;
  (answer) `% hardwood woodland conserved` — Hardwood Woodland = code 52 (13.6%), trap
  `cwhr-hardwood-woodland-is-code-52`; (clarify) `% of GAP-1 land in top-20% endemic
  richness` — genuinely ambiguous (endemic-metric + threshold-population forks), so the
  gold is to ASK, not answer; a preloaded `resolution` field carries the disambiguated
  answer (~20.8% for ACE AllTaxaEnd) to give if the model asks. `bench_mean_acc` is now
  nullable for grow-on-fix additions (not in the original 4-model benchmark), and
  clarify records gained an optional `resolution` field. First accuracy marks for
  `qwen` + `z-ai/glm-5.2` are recorded in `gold/ca-30x30.md` (both models silently
  answered the clarify question → FAIL). Related: geo-agent#303, ca-30x30#87,
  data-workflows#387, mcp-data-server#294.

### Changed
- **Re-verified the gold baseline against current NRP data vintage — no drift (#81).**
  WDPA advanced Dec-2025 → June-2026 (`WDPA_poly_Jun2026`, 306,985 features) and ca30x30's
  canonical file was re-confirmed authoritative. Re-ran the gold SQL for the four
  WDPA-dependent global-30x30 answers and both ca-30x30 GAP-status answers against
  `s3-west`: every value reproduced **exactly** (H3-hex aggregation at h8 is robust to
  WDPA's incremental additions). No expected-value edits to `gold/*.md` / `golden.json`;
  added provenance notes to the two gold headers recording the vintage they were
  re-verified against. Closes the loop from data-workflows#360.
- **Align ingress `timeout-client` with `timeout-server` (both 600s) — hygiene.**
  Added `haproxy-ingress.github.io/timeout-client: "600s"` so the client- and
  server-side idle timeouts match (the proxy calls upstream non-streaming, so a long
  completion leaves both sides idle). Does **not** resolve the ~300s ceiling on long
  single generations investigated in #82 — testing showed NRP's shared haproxy enforces
  a client timeout that this per-Ingress annotation doesn't override. #82 closed as
  resolved-by-finding: the practical answer for slow reasoning models (e.g. glm-5.2) is
  to run reasoning-OFF (consistently benchmarked as good OFF / not useful ON, #58), and
  the app exposes reasoning toggles — so the streaming/infra fix isn't worth pursuing.
- **Documented Claude prompt-caching routing (#75) — app selects the route by model id.**
  No code change: `anthropic/claude-*` already routes to OpenRouter (which maps the
  OpenAI-style `cache_control` breakpoint onto Anthropic's native param, so prompt
  caching lands), while bare `claude-*` routes to Anthropic's OpenAI-compat endpoint
  (which silently ignores `cache_control`). Verified end-to-end on
  `anthropic/claude-haiku-4.5`: a repeated ~6.8k-token cached prefix billed
  `cache_write_tokens` on the first call and `cached_tokens` on the second (~12× lower
  prefix cost). README's provider-routing section now spells out the two model ids
  side by side, the `anthropic/…` = "served by OpenRouter" naming gotcha, and the
  `"usage": {"include": true}` knob for surfacing cache accounting. Unblocks the
  geo-agent client half (per-model `prompt_cache: true`, already merged and off by
  default).
- **Nimbus (DSE) model renamed `nemotron` → `qwen`.** The `vllm-nimbus.carlboettiger.info`
  endpoint now serves `nvidia/Qwen3.6-35B-A3B-NVFP4` under the id `qwen` (was
  `nemotron`). Updated `config.json`'s `nimbus.models` to `["qwen"]` so the proxy
  (exact-match-then-prefix routing) forwards `model: "qwen"` to the nimbus endpoint;
  requests for `nemotron` no longer route anywhere. Requires a pod restart to take
  effect (config is git-synced at pod start).
- **Re-vendored `headless/mcp-client.js`** to match geo-agent upstream (#275 connect()
  race that could register zero MCP tools + reconnect-budget reset). `npm run
  check-drift` is clean again.
- **Headless runner resolves geo-agent via `GEO_AGENT_DIR` + `fresh-geoagent.sh`.**
  `run.js` now dynamic-imports the four geo-agent app modules from `GEO_AGENT_DIR`
  (default: the `../../geo-agent` sibling, so existing setups are unchanged). The
  new `headless/fresh-geoagent.sh` maintains an isolated `geo-agent@main` clone in
  a cache dir and prints its path, so `export GEO_AGENT_DIR="$(./fresh-geoagent.sh)"`
  gives a run its own pinned copy instead of depending on a shared dev checkout that
  other agents may be editing on branches. Only the app modules move; `mcp-client.js`
  stays vendored (bare-specifier resolution) and the script warns on drift.

### Added
- **New self-hosted provider `qwen3-cirrus`.** Adds the `qwen3-cirrus.carlboettiger.info`
  endpoint (qwen3 on the local k3s / cirrus host) to `config.json` under the model id
  `qwen3-cirrus` — distinct from nrp's `qwen3` and nimbus's `qwen` so the proxy's
  exact-match-then-prefix routing forwards it unambiguously. Reuses `NIMBUS_API_KEY`
  (same as the other `carlboettiger.info` vLLM endpoints) and is marked thinking-capable
  (`enable_thinking`). Requires a pod restart to take effect (config is git-synced at
  pod start).
- **Log the requested thinking mode `enable_thinking` (#64).** `log_request` now
  records `request.enable_thinking` — the mode the client **asked for** — alongside
  the existing response-side `has_reasoning_content`/`reasoning_content` (what the
  model actually **did**). Flattened to a typed `enable_thinking BOOLEAN` column
  (`null` = flag not sent / model default) in the consolidated Parquet schema and
  the per-turn session view; both cron jobs' re-flatten passes add the column to
  legacy files (as `null`) so the corpus stays on one schema. Disambiguates "reasoning
  off by request" from "model chose not to think" from "non-thinking model", making
  the effect of geo-agent's user-facing reasoning toggle (geo-agent#283) measurable
  from live traffic — not just the out-of-band headless A/B (#56/#60). See
  [LOGGING.md](LOGGING.md).
- **`ENABLE_THINKING` passthrough in the k8s matrix runner (#58).**
  `run-matrix-k8s.sh` now forwards an `ENABLE_THINKING` env (added to the export
  set, the `envsubst` allowlist, and the pod env in `matrix-job.yaml`), so a
  matrix sweep can pin reasoning on or off per pass. `run.js` (#56) turns it into
  the top-level `enable_thinking` flag, which the proxy maps to each model's
  `chat_template_kwargs` (qwen3/glm-5/kimi wired; gemma added in #57). Default
  `true` is behavior-preserving (reasoning-on is already the default; models
  without a `thinking_key` ignore it); the value is validated to `true`/`false`
  and never left empty (an empty-but-set value would read as an explicit `false`).
  Enables the two-pass reasoning ON/OFF assessment against the gold baseline (#58).

### Fixed
- **Headless runner no longer spuriously crashes slow-decode reasoning models (#61).**
  `run.js`'s fetch wrapper hard-capped every proxy call at 310s — *below* the agent's
  own 600s per-attempt budget — so a legitimately-slow reasoning call (glm-5/kimi with
  thinking ON, ~1 tok/s) was aborted mid-stream as `fetch failed`, which geo-agent
  classifies as a transient *network* error and retries on its tight 90s floor →
  `Request timed out after 90 seconds` → crash, no transcript. The wrapper cap is now
  derived from the agent budget (`llmTimeoutSec*1000 + 60s`) so it always sits above it
  and the agent's own clean timeout (full-budget retry) governs. New `--llm-timeout N`
  / `LLM_TIMEOUT_SECONDS` sets the agent's `llm_timeout_seconds` (default 600, behavior-
  preserving); `PER_FETCH_TIMEOUT_MS` overrides the wrapper backstop directly. Unblocks
  benchmarking reasoning-ON on slow models (#58). Startup banner now prints both effective
  timeouts.
- **`temperature` no longer force-sent to models that reject it.** The proxy
  unconditionally injected `temperature` (default `0.0`) into every upstream
  payload, so the newest Anthropic models — Claude Sonnet 5, Opus 4.8/4.7, Fable 5
  — returned `400 "temperature is deprecated for this model"` (they removed the
  sampling params entirely). Added a per-provider `no_sampling_params` list of
  model IDs (config-driven, matched exact-then-prefix like routing, and populated
  for the `anthropic` provider); `temperature`/`top_p` are dropped for those models
  and left untouched for everything else, so the forced `temperature: 0.0`
  determinism default (#33) still holds for open models and older Anthropic models
  (`claude-sonnet-4-6`, `claude-haiku-4-5`) that still accept it. Requires a pod
  restart to pick up the config change. (Follow-up: the `PROVIDERS` builder copies
  a fixed key whitelist from `config.json`, so `no_sampling_params` also had to be
  added there — without it the request-time lookup always saw an empty list and the
  guard never fired.)
- **nimbus `qwen` ignored `enable_thinking`; its reasoning trace wasn't logged (#66).**
  Two fixes for the direct nimbus vLLM endpoint (`nvidia/Qwen3.6-35B-A3B-NVFP4`):
  (1) added `nimbus.thinking_models = {"qwen": "enable_thinking"}` to `config.json` —
  the block had no `thinking_models`, so `proxy_chat` dropped the client's
  `enable_thinking` flag (`no thinking_key configured — ignoring`) and the endpoint
  reasoned regardless. Verified against the endpoint: `chat_template_kwargs=
  {"enable_thinking": false}` suppresses the trace, `true` restores it. (2) `log_response`
  now reads `message.reasoning_content or message.reasoning` — nimbus emits the trace
  under `reasoning` (not `reasoning_content` like NRP), so `has_reasoning_content` /
  `reasoning_content` were empty for nimbus even when it clearly reasoned. Pairs with
  the request-side `enable_thinking` column (#64) to make requested-vs-observed reasoning
  analyzable for nimbus. Requires a pod restart (config git-synced at boot).
- **gemma/gemma-small-e4b `enable_thinking` was silently ignored (#57).** These
  NRP models support disabling reasoning via `chat_template_kwargs={"enable_thinking":
  false}`, but they were absent from `config.json`'s `nrp.thinking_models`, so
  `proxy_chat` found no `thinking_key` and dropped the client's top-level
  `enable_thinking` flag (logging `no thinking_key configured — ignoring`) — the
  toggle appeared to work client-side but had no effect. Added `gemma` and
  `gemma-small-e4b` with the `enable_thinking` key. Unblocks including gemma in the
  reasoning ON/OFF assessment (#58).

### Added
- **Capture upstream response headers on the error path (#44).** On
  `httpx.HTTPStatusError`, `proxy_chat` logged only the status code and (often
  empty) body, discarding the response headers that distinguish a genuine
  rate-limit (`429` + `retry-after`/`x-ratelimit-*`) from a dead-backend gateway
  failure (naked `500`, `content-length: 0`, no `server`/`x-request-id`). That
  distinction was previously only catchable live with `curl -i` and impossible to
  recover after the fact. Now an allow-listed subset (`retry-after`,
  `x-ratelimit-{limit,remaining,reset}`, `x-request-id`, `server`, `date`,
  `content-length`) is captured into the error response log under
  `entry.upstream_headers`, queryable via `json_extract(entry,'$.upstream_headers')`.
  Allow-list only (no full header bag); values pass through the scrubber for
  defense in depth. Only the `HTTPStatusError` branch has a response to read —
  the timeout/connection branches fail without one. Not promoted to a flat
  consolidated column (entry-JSON access suffices for occasional debugging).
- **Standing baseline question set for guidance-change regression testing (#40).**
  New `headless/baseline/`: 22 analytical questions with operator-verified golden
  answers + authoritative SQL (`gold/`), seeded from the open-model benchmark
  (`headless/experiments/2026-06-26-or-openmodel-bench`). `golden.json` tags each
  question with the **trap it guards** (the #42 rule-store key), an `accept` rule,
  and first-run difficulty (`bench_mean_acc`). This is the durable set the
  MCP-server guidance-change gate regresses against (per-question/instance-level,
  not aggregate; gold is operator-verified, never model consensus). Encodes the
  dev-MCP targeting requirement (validation must hit `dev-duckdb-mcp`, not prod).
  `build_golden.py` regenerates the manifest; grow-on-fix as new traps are found.
- **Forward sampling/routing knobs instead of dropping them (#47).** `proxy_chat`
  rebuilt the upstream payload from a hard whitelist (`model`/`messages`/
  `temperature` + `tools`), so any other client field was silently dropped before
  forwarding. Added `top_p`, `seed`, `stop`, `max_tokens`, and `response_format`
  to `ChatRequest` and forward each verbatim when present (non-None) on any
  provider. The OpenRouter-isms — the `provider` routing block (`zdr`/`order`/
  `only`/`require_parameters`, ...) and top-level `usage` (`{"include": true}`) —
  are guarded to `provider_name == "openrouter"`, since a strict OpenAI-compatible
  server (e.g. vllm) may reject them. This unblocks per-request `seed`/`top_p`
  determinism (geo-agent#266), provider steering for cache/cost, and per-request
  `provider.zdr`. `cache_control` inside
  message content blocks already passed through (the `messages` array is forwarded
  verbatim); the NRP `cache_salt` path is unchanged. Relates to geo-agent#273.

### Fixed
- **`config.json`: corrected two stale NRP model ids that 404'd at the gateway.**
  `ellm.nrp-nautilus.io`'s `/v1/models` no longer serves `glm-4.7` or
  `gemma-4-e4b`; requests for them returned `404 No matching route found`. Renamed
  to the currently-served ids `glm-5` and `gemma-small-e4b` (and updated the
  `thinking_models` key `glm-4.7` → `glm-5`).

### Added
- **OpenRouter: link `z-ai/`, `minimax/`, and `moonshotai/` model families.**
  Added these three vendor prefixes to `config.json`'s OpenRouter `models` list
  (and the in-code fallback + README provider table), so ids like `z-ai/glm-5.2`,
  `minimax/minimax-m3`, and `moonshotai/kimi-k2.7-code` route to OpenRouter
  instead of falling through to the NRP default. Enables an open-model
  performance/accuracy evaluation across these families. The proxy reads
  `config.json` from a fresh `git clone` of `main` at pod boot, so this reaches
  prod on the next `rollout restart`. (Also synced the stale `glm-4.6`→`glm-5`
  and missing `nvidia/` entries in the in-code fallback default.)
- **Headless matrix: `GEO_AGENT_BRANCH` to pin the geo-agent framework clone.**
  The matrix Job hard-coded a `main` clone of `boettiger-lab/geo-agent`, which
  supplies the framework (`Agent` / `DatasetCatalog` / `ToolRegistry` /
  `createMapTools`) the runner imports — so there was no way to evaluate a
  code-level geo-agent change before it merged and shipped in a pinned release.
  `run-matrix-k8s.sh` now accepts `GEO_AGENT_BRANCH` (default `main`) and the Job
  clones that branch, mirroring the existing `APP_BRANCH`. Run the matrix once on
  a fix branch and once on `main` to A/B a change (e.g. a tool-description
  variant) across the open model collection before pinning the fleet.
- **Query-ready consolidated logs: flattened columns + a materialized session
  view (#31).** The daily consolidation now promotes the hot fields
  (`session_id`, `client`, `provider`, `model`, `message_count`, `tools_count`,
  `user_question`, `latency_ms`, `has_tool_calls`, `has_content`, `tool_calls`,
  `tool_results`, `tokens`, `error`) to typed columns alongside the verbatim
  `entry` blob, removing the `entry::JSON->>` cast traps for common queries while
  staying backward-compatible (existing `entry`-based queries still work). A new
  `sessions/{daily,monthly}/` tier materializes one row per **turn** — request
  joined to its response, keyed on `session_key` (`session_id`, or an
  `anon:<hash>` fallback) and ordered by `turn_idx` — so reconstructing a session
  ("every turn of X in order, with tool calls and results") is a single flat
  `SELECT` with no manual request/response interleaving. The daily job backfills
  session views for already-consolidated days that lack one; the monthly rollup
  rebuilds the view over the whole month (correct cross-midnight `turn_idx`) and
  reads daily files with `union_by_name=true` so a month mixing legacy
  (entry-only) and flattened daily files merges cleanly. Both jobs also run a
  **self-healing schema-upgrade pass** that re-flattens any legacy 5-column
  consolidated file in place from its preserved `entry` blob (lossless,
  idempotent), so the whole `consolidated/**` corpus converges to one schema and
  old logs gain the flat columns too — no mixed-schema barrier for analysts.
  Existing `entry`-based queries were never at risk (DuckDB name-matches common
  columns across a mixed glob). `LOGGING.md` / `AGENTS.md` document both schemas,
  the `sessions/**` ⟂ `consolidated/**` glob split, and the mixed-glob caveat.

### Fixed
- **Response logging restored (#37).** Since the #26 (X-Client) deploy, the
  `async with httpx.AsyncClient(...) as client` block shadowed the `client`
  X-Client header parameter, so `log_response(..., client=client)` passed the
  httpx client object; `json.dumps` then raised inside the `@_never_raises`
  wrapper and **every response was silently dropped from S3** (requests were
  unaffected — they log before the block). Renamed the context var to
  `http_client`. Added a handler-level regression test that drives `proxy_chat`
  with a mocked upstream and asserts a serializable `type: "response"` entry
  lands in the buffer.

## [0.1.0] - 2026-06-24

First tagged release. The proxy has run in production (`biodiversity` namespace,
`https://open-llm-proxy.nrp-nautilus.io`) since 2026-02-26; this release captures
that accumulated state as a baseline and starts tracking changes going forward.

### Added
- Multi-provider routing for `/v1/chat/completions` across NRP, OpenRouter,
  Nimbus, and a direct Anthropic (OpenAI-compatible) provider, selected by model
  name (#21).
- `session_id` is now populated from the OpenAI `user` request-body field
  (falling back to an `X-Session-Id` header), giving every log an exact
  session key instead of the lossy `(origin, user_question)` heuristic. `user`
  is logged only, never forwarded upstream (#31, #34).
- `X-Client` request header captured into logs to correlate behavior with a
  client release (#26).
- Training-grade logging: full response `content`/`reasoning_content`, full
  `tool_calls`, capture modes (`summary`/`full`), per-field caps, system-prompt
  dedup, and always-on credential scrubbing (#25).
- Tiered S3 log storage: raw JSONL → daily Parquet → monthly Parquet via
  consolidation CronJobs; `sync-logs.sh` for local-first analysis (#11, #15).
- `headless/` session-replay runner that imports geo-agent live, plus k8s Job
  driver for model × question matrix sweeps (#17, #18, #19).
- One-off `scrub-historical-logs.py` job to redact leaked credentials from
  pre-scrubbing Parquet in place (idempotent).
- `geo-agent-training` skill and `duckdb-geo` MCP server config (#22, #23).

### Changed
- Default `temperature` is `0.0` (was `0.7`) (#33).
- S3 log flush interval reduced from 300s to 60s (`FLUSH_INTERVAL`).
- Provider error truncation raised 200 → 1000 chars for debugging.
- Scaled to 3 replicas with collision-safe flush keys and HA scheduling.

### Fixed
- Re-queue buffered log entries on flush failure instead of dropping them (#27).
- DNS resilience: per-pod CoreDNS caching sidecar with `serve_stale`, plus
  `ndots`/`attempts` tuning to curb upstream `EAI_AGAIN` 502s (#29, #30).
- `boto3` added to `requirements.txt` — it was a runtime + test dependency
  missing from CI, which had been red since #27.

### Infrastructure notes
- CORS is enforced at the haproxy **ingress**, not the app — custom request
  headers must be added to `cors-allow-headers` in `ingress.yaml` (#26).
- Pods pull application code by cloning `main` at startup (init container); a
  rollout is `kubectl rollout restart`, no image build.

[Unreleased]: https://github.com/boettiger-lab/open-llm-proxy/compare/v0.3.1...HEAD
[0.3.1]: https://github.com/boettiger-lab/open-llm-proxy/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/boettiger-lab/open-llm-proxy/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/boettiger-lab/open-llm-proxy/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/boettiger-lab/open-llm-proxy/releases/tag/v0.1.0
