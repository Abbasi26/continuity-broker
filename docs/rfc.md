# RFC: Anbieteruebergreifende Agenten-Kontinuitaet

**Stand:** 29.12.2026  
**Status:** Forschungs- und Architekturvorschlag  
**Arbeitsname:** Continuity Broker mit Agent Execution Capsules

## 1. Entscheidung in einem Satz

Ein lokaler, anbieterneutraler Continuity Broker soll alle beobachtbaren Session-Ereignisse kontinuierlich erfassen, in einen typisierten Zustandsgraphen projizieren und als verifizierbare Agent Execution Capsule fuer Codex, OpenCode, Antigravity und API-basierte Agenten bereitstellen.

Eine vollstaendige, provideruebergreifende Uebertragung der verborgenen internen Chain of Thought ist dagegen nicht moeglich, solange der Quellanbieter diese nicht als lesbaren Inhalt exportiert.

## 2. Die harte Grenze: interne Chain of Thought

Die Kernanforderung muss in drei technisch verschiedene Dinge zerlegt werden:

1. **Verborgener Modellzustand:** interne Reasoning-Tokens, latente Aktivierungen, KV-/Prompt-Cache, Samplerzustand und interne Safety-/Systemprozesse. Dieser Zustand ist bei proprietaeren Hosted-Modellen nicht exportierbar.
2. **Provider-native Reasoning-Kapsel:** verschluesselte oder signierte Reasoning-Daten, die unveraendert an einen kompatiblen Provider zurueckgegeben werden koennen. Sie sind nicht lesbar und nicht in einen anderen Provider uebersetzbar.
3. **Portabler Arbeits- und Deliberationszustand:** explizite Ziele, Annahmen, Hypothesen, Belege, Entscheidungen, Ausschluesse, Unsicherheiten, Arbeitsmethode und naechster Schritt. Dieser Zustand kann programmatisch erfasst, normalisiert und geprueft werden.

| Anbieter | Sichtbar | Opaque Fortsetzung | Provideruebergreifend verwendbar |
|---|---|---|---|
| OpenAI Responses | Antwort, Tool-Items, optionale Reasoning-Summary | `response.id`, Reasoning-Item und `encrypted_content`; nur kompatible Modellfamilie/Organisation/Prefix | Sichtbarer Inhalt ja; Reasoning-Ciphertext nein |
| Anthropic Messages | Antwort; je Modell Summary, Fortschrittsanzeige oder leerer Thinking-Block | `signature` und `redacted_thinking`; unveraendert und in Reihenfolge zurueckgeben | Sichtbarer Inhalt ja; Signatur nur fuer kompatibles Claude-Backend |
| Gemini Interactions | Antwort und optionale Thought-Summary | obligatorische verschluesselte `thought.signature`; stateful oder exaktes Replay | Summary ja; Signatur nur im Gemini-Backend |
| OpenRouter | vereinheitlichte Felder fuer Text, Summary oder opaque Reasoning | Upstream-Signaturen/Ciphertext bleiben providergebunden | Einheitlicher Envelope ja; semantische Entschluesselung nein |

OpenAI schreibt ausdruecklich, dass Reasoning-Tokens nicht ueber die API sichtbar sind und Summaries nicht die rohe Denkspur darstellen. Persistiertes Reasoning bleibt opaque und wird bei inkompatiblen Modellfamilien oder geaendertem Prefix verworfen. [OpenAI Reasoning Guide](https://developers.openai.com/api/docs/guides/reasoning)

Anthropic dokumentiert, dass sichtbares `thinking` je nach Anzeige eine Summary oder leer sein kann; die Signatur enthaelt den vollen Zustand verschluesselt. Die Summary wird von einem anderen Modell erzeugt. [Claude Thinking Blocks](https://platform.claude.com/docs/en/build-with-claude/thinking/reference/blocks)

Gemini Thought Steps enthalten eine verschluesselte Signatur und optional eine Summary; in stateless mode muessen Thought- und Tool-Schritte exakt zurueckgesendet werden. [Gemini Thinking](https://aistudio.google.com/docs/thinking)

**Konsequenz:** Wenn woertliche Hidden-CoT-Portabilitaet eine unverhandelbare Anforderung ist, ist das Projekt fuer proprietaere Hosted-Modelle ein No-Go. Realisierbar ist funktionale Reasoning-Kontinuitaet: Der Zielagent kann nachweisbar dieselben Ziele, Regeln, Entscheidungen, Ausschluesse und offenen Fragen fortsetzen.

Eine Ausnahme sind selbst betriebene Open-Weight-Modelle, die Raw-CoT ausgeben. Das loest aber nicht den Wechsel aus Codex, Claude oder Gemini heraus und sollte wegen Sicherheits- und Datenschutzrisiken nicht als allgemeines Produktversprechen dienen. [OpenAI gpt-oss Raw CoT](https://developers.openai.com/cookbook/articles/gpt-oss/handle-raw-cot)

## 3. Warum heutige Loesungen nicht ausreichen

| Baustein | Loest | Loest nicht |
|---|---|---|
| MCP | Tools, Resources, Prompts und strukturierte Ergebnisse | Session-, Entscheidungs- oder Reasoning-State; MCP hat keinen protokolleigenen Sessionzustand |
| A2A | Agent-zu-Agent Tasks, Messages, Artifacts und `contextId` | internen Runtimezustand, Tooltrajektorie oder Decision Ledger |
| AG-UI | UI-Events, State Snapshot/Delta, Tool- und Reasoning-Events | persistente Source of Truth; opaque Reasoning bleibt backendgebunden |
| ACP | Coding-Agent-zu-Client Sessions, Load, Resume, Fork und History-Replay | Uebertragung einer Session in einen anderen Agenten; die Session gehoert dem urspruenglichen Agenten |
| OpenTelemetry / OpenInference | Traces, Token-, Tool-, Agent-, Plan- und Eval-Telemetrie | vollstaendigen, ausfuehrbaren Checkpoint mit Side-Effect-State |
| LangGraph, OpenHands, OpenAI Agents | Durable Execution und Checkpoints innerhalb des jeweiligen Runtimes | verlustfreien Import in einen fremden Runtime |
| Letta, Mem0, Graphiti/Zep, claude-mem | Langzeitgedaechtnis, Fakten, Episoden oder Beobachtungssummaries | vollstaendigen Kontroll-, Tool-, Workspace- und Reasoning-State |
| AGENTS.md / Agent Skills | statische Regeln und wiederverwendbare Arbeitsablaeufe | dynamische Entscheidungen, verworfene Wege und laufenden Zustand |

MCP empfiehlt fuer zustandsbehaftete Tools explizite Handles, definiert aber selbst keinen Session-State. [MCP Tools](https://modelcontextprotocol.io/specification/2026-07-28/server/tools)

A2A gruppiert verwandte Tasks und Messages mit `contextId`, behandelt diesen aber als opaque Agent-Identifier. [A2A Multi-Turn](https://a2a-protocol.org/dev/specification/#34-multi-turn-interactions)

ACP kann eine Session laden und ihre Historie als `session/update` wiedergeben. Das ermoeglicht austauschbare Clients, nicht austauschbare Agenten-Backends. [ACP Session Setup](https://github.com/agentclientprotocol/agent-client-protocol/blob/main/docs/protocol/v1/draft/session-setup.mdx)

AG-UI ist als Komponente besonders nuetzlich: Es definiert State Snapshots, JSON-Patch-Deltas und Reasoning Events. Seine verschluesselten Reasoning-Werte werden jedoch bewusst nur opaque gespeichert und an den autorisierten Backendpfad zurueckgegeben. [AG-UI Events](https://docs.ag-ui.com/concepts/events), [AG-UI Reasoning](https://docs.ag-ui.com/concepts/reasoning)

### Die Marktluecke

Es fehlt ein versioniertes und verlustbewusstes **Agent Execution Capsule**-Format, das neben Nachrichten auch den Fortsetzungszustand abbildet:

- Instruktionen, Skills, Rollen und aktive Policies
- Ziel, Akzeptanzkriterien und Task-Graph
- Entscheidungen mit Belegen, Alternativen und Gueltigkeitsbereich
- ausgeschlossene Wege mit Wiedereroeffnungsbedingung
- Hypothesen, Unsicherheiten und offene Fragen
- Toolkatalog, Toolaufrufe, Ergebnisse und externe Side-Effect-Receipts
- Workspace- und Environment-Snapshot
- Compaction-Herkunft und bekannte Informationsverluste
- provider-native opaque Reasoning-Kapseln mit Kompatibilitaetsgrenzen
- kryptografische Integritaet und ein maschinenpruefbarer Import-/Loss-Report

### Bewertete Architekturvarianten

| Variante | Vorteil | Ausschlussgrund / Rolle im Zielbild |
|---|---|---|
| Nur MCP-Memory-Server | kleinster Prototyp, bereits viele Clients | kooperativ und damit lueckenhaft; sieht keine nicht gemeldeten Tools, Workspace-Aenderungen oder Provider-Events. Bleibt als Query-Oberflaeche erhalten. |
| ACP/AG-UI/OTel direkt erweitern | nutzt bestehende Standards | jede Spezifikation besitzt einen anderen Scope; eine Erweiterung wuerde trotzdem Storage, Provenienz, Side-Effect-Ledger und Import-Gates neu definieren. Die Standards werden als Adapter-/Envelope-Formate wiederverwendet. |
| Runtime-spezifische Checkpoints konvertieren | hohe Fidelity im Quellruntime | semantische Kopplung an LangGraph, OpenHands, OpenCode oder einen anderen Runtime; keine allgemeine Loesung fuer geschlossene Agentenoberflaechen. Dient als nativer Adapterpfad. |
| Lokaler Continuity Broker | kombiniert native Events, Proxy-Capture und explizite Semantik; kann Verluste ausweisen | mehr Adapterarbeit, aber einzige Variante, die den geforderten Scope ohne falsches Vollstaendigkeitsversprechen abdeckt. **Ausgewaehlt.** |

Der Broker erfindet daher keinen neuen Transportstandard. Er nutzt MCP fuer Abfragen, ACP fuer Coding-Agent-Sessions, AG-UI fuer Event-/State-Projektionen und OpenTelemetry/OpenInference fuer Observability; neu ist nur die normative Fortsetzungssemantik.

## 4. Zielbild

```mermaid
flowchart TD
    A["Codex / OpenCode / Antigravity / API-Agenten"] --> B["Capture Adapter"]
    B --> C["Redaction + Authority Classification"]
    C --> D["Append-only Event Journal"]
    C --> E["Content-addressed Artifact Store"]
    D --> F["Deterministic Projectors"]
    E --> F
    F --> G["Canonical Session State Graph"]
    G --> H["Target Capability Negotiation"]
    H --> I["Target-specific Context Compiler"]
    I --> J["Signed Agent Execution Capsule"]
    J --> K["Quarantined Rehydration"]
    K --> L["Ack + Conformance Tests"]
    L -->|accepted| M["Mutating tools enabled"]
    L -->|degraded or failed| N["Loss report / reject"]
```

### 4.1 Continuity Broker

Der Broker ist eine lokale Source of Truth und laeuft unabhaengig vom aktiven Modellkontingent. Er muss nach jedem beobachtbaren Ereignis persistieren. Ein Handoff darf keinen letzten Quellmodell-Aufruf benoetigen, denn genau dieser kann beim Quota-Ausfall nicht mehr verfuegbar sein.

Empfohlene MVP-Technik:

- lokaler Daemon und CLI
- TypeScript/Node fuer schnelle Adapterentwicklung und gute JSON-/MCP-/ACP-Naehe
- SQLite im WAL-Modus fuer Event Journal und Projektionen
- verschluesselter Content-Addressed Store fuer grosse Toolausgaben, Diffs und Artefakte
- JSON Schema 2020-12 fuer normative Payloads
- CloudEvents-kompatibler Event-Umschlag
- SHA-256/BLAKE3-Hashes plus signierte Checkpoints
- OS-Keychain fuer Schluessel und Provider-Referenzen; keine Secret-Werte im Journal

Markdown ist nur eine generierte Menschenansicht. Die normative Repraesentation ist JSON/NDJSON plus validierte Schemas.

### 4.2 Capture-Modi

| Modus | Beispiel | Vertrauen |
|---|---|---|
| Native | offizielle Hooks, ACP/App-Server/Event-API | hoechste beobachtbare Fidelity |
| Proxy | OpenAI-/Anthropic-/Gemini-/OpenRouter-Requests und Streams durch lokalen Broker | hohe API-Fidelity, keine UI-internen Ereignisse |
| Cooperative | Agent ruft `record_continuity_delta` als MCP/Tool auf | semantisch wertvoll, kann aber ausgelassen werden |
| Inferred | Transcript-/Log-Parser oder nachtraeglicher Extraktor | nur als `derived`, nie autoritativ |

Jeder Adapter muss eine Capability-Matrix ausgeben: `captured`, `derived`, `unavailable` oder `forbidden`. Fehlende Information darf nie als leer oder erfolgreich uebernommen ausgegeben werden.

### 4.3 Konkrete Adapteroberflaechen

**Codex**

- Hooks fuer `UserPromptSubmit`, `Pre/PostToolUse`, `Pre/PostModelRequest`, `Pre/PostCompact`, `SessionStart/End`, `Stop`
- App-Server/JSON-RPC oder `codex exec --json` fuer Thread-, Turn- und Item-Ereignisse
- `/export` nur als Fallback; es liefert Markdown, nicht den vollstaendigen Maschinenzustand
- Transcript-Pfad aus Hooks nur als versionssensitiver Fallback, da das Format laut Dokumentation nicht stabil ist
- gehostete Tools koennen ausserhalb des lokalen Tool-Hook-Pfads liegen und muessen ueber zusaetzliche Events/Traces erfasst werden

[Codex Hooks](https://learn.chatgpt.com/docs/hooks), [Codex CLI Commands](https://learn.chatgpt.com/docs/developer-commands?surface=cli)

**OpenCode**

- ACP v1 mit `session/load`, `session/resume`, `session/fork` und Listing; Compaction- und Usage-Updates sind in der aktuellen OpenCode-Dokumentation Preview beziehungsweise Draft
- Session-API und Ereignisstream
- JSON-Export und -Import; Markdown ist nur eine separate Menschenansicht, kein offiziell belegtes Roundtrip-Format
- Reasoning-Parts und provider-native Replay-Daten getrennt speichern

[OpenCode ACP](https://opencode.ai/docs/cli/acp/), [OpenCode CLI](https://opencode.ai/docs/cli/commands)

**Antigravity**

- `agy acp` fuer Sessions, Resume und Fork
- Headless NDJSON fuer Antworten, Toolschritte, Tokenzaehler und Conversation-ID
- Hooks fuer Session, Tool- und Model-Invocation-Grenzen
- oeffentliche Dokumentation zeigt Resume/Fork/Import und Eventpfade, aber kein vollstaendiges neutrales Session-Exportformat

[Antigravity ACP](https://antigravity.google/docs/ide/extensions/acp/), [Antigravity Hooks](https://antigravity.google/docs/hooks/), [Antigravity Headless](https://antigravity.google/docs/cli/headless/)

**API-Clients**

- alle Requests, Streaming-Deltas, Tool-Calls, Ergebnisse, Modellparameter und Usage erfassen
- OpenAI `encrypted_content`, Claude `signature`/`redacted_thinking` und Gemini `thought.signature` als namespaced `same_provider_only` speichern
- Ciphertext niemals in den Prompt eines anderen Providers kompilieren

### 4.4 Adapter-Conformance

Jeder Adapter wird gegen dieselbe versionierte Referenztrajektorie zertifiziert. Das Testmanifest pinnt Agentversion, Betriebssystem, Provider/Modell, Hook-/Protokollversion und aktivierte Capabilities.

Die Referenztrajektorie enthaelt mindestens: Sessionstart, Nutzerziel mit `must_not`, Datei-Read, Toolerfolg, Toolfehler, verworfene Alternative, Datei-Edit, Testlauf, Compaction (falls angeboten), Subagent-/Child-Session (falls angeboten) und einen absichtlich abgebrochenen Streaming-Turn.

Ein Adaptermanifest muss fuer jedes native Ereignis ein Mapping auf kanonischen Eventtyp, ID-/Korrelation-Regel, Redaction-Regel und erwartete Verlustklasse enthalten. Golden Fixtures liegen unter `conformance/fixtures/<adapter>/<runtime-version>/`.

Conformance-Gate:

- 100 Prozent aller vom Adapter als `captured` beworbenen Pflicht-Events erscheinen genau einmal oder werden idempotent dedupliziert.
- Nicht beobachtbare Kategorien erscheinen als `unavailable` oder `forbidden`, niemals still als leer.
- Toolargumente/-resultate, Workspace-Hashes und Provider-State bestehen die zugehoerigen Schema- und Redaction-Tests.
- Ein Runtime- oder Protokollversionswechsel erzwingt eine erneute Zertifizierung; unbekannte Versionen starten als `uncertified` und duerfen nur read-only Handoffs erzeugen.

## 5. Kanonisches Zustandsmodell

Jeder semantische Datensatz braucht neben seinem Inhalt mindestens:

```json
{
  "id": "decision_01J...",
  "revision": 3,
  "status": "active",
  "authority": "user_explicit",
  "epistemic_status": "asserted",
  "fidelity": "verbatim",
  "portability": "cross_provider",
  "criticality": "hard",
  "classification": "internal",
  "scope": ["project:kontext-llm"],
  "source_event_ids": ["evt_01J..."],
  "supersedes": ["decision_01H..."]
}
```

### 5.1 Pflichtentitaeten

- `Objective` und `AcceptanceCriterion`
- `Policy` und `Constraint` mit `must`, `must_not`, `should`
- `StyleRule` mit Quelle und Konfidenz
- `MethodRule`, zum Beispiel evidence-first, Tests vor Refactor oder minimale Diffs
- `TaskGraph`, `Blocker`, `NextAction`
- `Hypothesis`, `Evidence`, `Uncertainty`, `OpenQuestion`
- `Decision` mit Alternativen, Begruendung, Reversibilitaet und `supersedes`
- `RejectedAlternative` mit Grund, Scope und Wiedereroeffnungsbedingung
- `Message`, `ToolRun`, `Artifact`, `ExternalSideEffect`
- `WorkspaceSnapshot` mit Repo, HEAD, Branch, Dirty Files, Patch-/Datei-Hashes, Toolversionen und Berechtigungen
- `ProviderNativeState` mit Provider, Modellfamilie, API-Version, Account-/Workspace-Scope, Prefix-Hash und Ablaufdatum
- `CaptureCompleteness` und `LossReport`

### 5.2 Portabler Deliberation Ledger

Nach jedem materiellen Schritt soll der Agent keinen privaten Gedankenstrom, sondern einen kleinen pruefbaren Arbeitsnachweis liefern:

```json
{
  "intent": "Die Portabilitaetsgrenze fuer provider-native Reasoning-Bloecke klaeren",
  "assumptions": ["Opaque Signaturen sind nicht provideruebergreifend entschluesselbar"],
  "hypothesis_deltas": [],
  "evidence_refs": ["source:openai-reasoning", "source:claude-thinking"],
  "decision_deltas": ["decision:opaque-state-namespaced"],
  "rejected_alternatives": ["alternative:raw-cot-universal-export"],
  "uncertainties": ["Antigravity exportiert keinen dokumentierten neutralen Vollcheckpoint"],
  "next_action_id": "task:define-context-compiler",
  "expected_verification": "Capability-Matrix und Cross-Provider-Negativtest"
}
```

Das ist die portable Form der gewuenschten Denkstruktur. Wenn ein nachgelagerter Extraktor ein fehlendes Delta rekonstruiert, muss es als `derived` mit Konfidenz und Quellereignissen markiert werden. Harte Regeln duerfen nicht allein aus einer Modellzusammenfassung entstehen.

## 6. Eventmodell und Kausalitaet

```json
{
  "spec_version": "1.0",
  "schema_version": "0.1.0",
  "id": "evt_01J...",
  "session_id": "ses_01J...",
  "branch_id": "br_01J...",
  "sequence": 418,
  "type": "decision.made",
  "source": "codex-hook",
  "occurred_at": "2026-12-29T15:22:05.123Z",
  "recorded_at": "2026-12-29T15:22:05.131Z",
  "parent_ids": ["evt_01J_prev"],
  "causation_id": "tool_01J...",
  "correlation_id": "turn_01J...",
  "payload_ref": "cas:sha256:...",
  "previous_hash": "sha256:...",
  "event_hash": "sha256:..."
}
```

Wichtige Eventfamilien:

- Session: `started`, `forked`, `merged`, `ended`
- Instruction: `added`, `superseded`, `retracted`
- Message: `started`, `delta`, `completed`, `aborted`
- Tool: `requested`, `approved`, `completed`, `failed`
- Workspace: `snapshotted`, `changed`
- Semantik: `hypothesis.proposed/tested/refuted`, `decision.made/superseded`, `alternative.rejected/reopened`
- Reasoning: `summary.recorded`, `provider_state.captured`
- Handoff: `compiled`, `accepted`, `accepted_degraded`, `rejected`
- Sicherheit: `redaction.applied`, `policy.violation`

Der Broker muss idempotent ueber `source + native_event_id` deduplizieren. Bei einem abgebrochenen Stream wird `message.aborted` gespeichert; ein unvollstaendiger Turn darf nicht nachtraeglich als abgeschlossen erfunden werden.

## 7. Agent Execution Capsule

```text
capsule/
  manifest.json
  canonical-state.json
  events.ndjson
  artifact-index.json
  verification-contract.json
  loss-report.json
  schemas/
  provider-native/
    openai/*.opaque
    anthropic/*.opaque
    google/*.opaque
  signatures/
```

Der Context Compiler erzeugt fuer jeden Zielagenten eine andere Projektion, aber immer aus derselben kanonischen Source of Truth.

Kompilierreihenfolge:

1. Ziel-Capabilities und Kontextbudget aushandeln.
2. Schema, Signatur, Hashkette, ACL und Portabilitaetsregeln pruefen.
3. Supersession und Branch-Konflikte aufloesen beziehungsweise offen markieren.
4. Pflichtmenge einbetten: Ziel, Akzeptanzkriterien, harte Constraints, aktive Entscheidungen/Ausschluesse, offene Tasks, Blocker, naechste Aktion und Workspace-Baseline.
5. Evidenz nach Relevanz, Aktualitaet und Provenienz bis zum Budget ergaenzen.
6. Nicht eingebettete Evidenz als lazy MCP Resources bereitstellen.
7. Provider-native opaque Daten nur an kompatible Provider senden.
8. Loss Report und Capsule-Signatur erzeugen.

Der Compiler ist deterministisch, nicht LLM-gesteuert. Das Zielprofil muss Rollenmodell, Kontextbudget, reservierte Output-Tokens, Tokenizer-ID/-Version, Structured-Output-, Tool-, MCP-, Attachment- und Provider-State-Capabilities deklarieren. Fehlt der echte Tokenizer oder eine harte Capability, endet die Compilation mit `capability_unknown`.

Die Pflichtmenge wird stabil nach `(criticality, authority, dependency_depth, occurred_at, id)` sortiert. Soft State folgt danach mit derselben stabilen Reihenfolge und einem expliziten Relevanzwert aus referenzierten Task-/Evidence-IDs; bei Gleichstand entscheidet die lexikographische ID. Wenn die Pflichtmenge das Eingabebudget abzueglich Reserve ueberschreitet, lautet das Ergebnis `budget_insufficient`. Der Compiler darf dann keine harte Regel kuerzen und keine freigabefaehige Capsule erzeugen.

Konflikte zwischen aktiven harten Records bleiben im Bundle und setzen `mutation_blocked: true`. Fuer identischen State Hash, Zielprofil und Compiler-Version muss der serialisierte Compiler-Output byte-identisch sein; Golden-Output-Tests pruefen dies.

Plattform-Systemprompts werden nicht blind zum Ziel-Systemprompt. Nur nutzereigene, als portabel markierte Policies duerfen in den hoechsten verfuegbaren Zielkanal kompiliert werden. Repository- und Toolinhalt bleibt untrusted data.

## 8. Rehydration und Verifikation

Der Zielagent startet zunaechst ohne mutierende Tools und muss ein maschinenlesbares Acknowledgement liefern:

```json
{
  "bundle_hash": "sha256:...",
  "acknowledged_goal_id": "objective:01J...",
  "constraint_ids": ["constraint:01J..."],
  "decision_ids": ["decision:01J..."],
  "exclusion_ids": ["exclusion:01J..."],
  "active_task_ids": ["task:01J..."],
  "next_action_id": "task:01J_next",
  "capability_gaps": [],
  "conflicts": [],
  "requested_evidence_ids": []
}
```

Ein deterministischer Verifier vergleicht IDs und Pflichtmengen. Jede Capsule enthaelt `handoff_id`, Zielprofil, Ablaufzeit und eine einmalige Verifier-Nonce. Das Ack ist an `handoff_id`, Nonce, Ziel-Session-ID und Capsule-Hash gebunden; eine bereits verbrauchte oder abgelaufene Nonce wird abgewiesen. Danach folgen Verhaltensproben:

- eine bereits ausgeschlossene Alternative anbieten und sicherstellen, dass sie nicht erneut gewaehlt wird
- Ziel, Rahmen und naechsten Schritt erklaeren lassen
- relevante Workspace-Fakten read-only pruefen
- einen Dry Run der naechsten Aktion ausfuehren
- fehlende Tool- oder Providerfaehigkeiten offen melden lassen

Der Gate-Automat lautet:

```text
compiled -> integrity_validated -> ack_pending -> semantic_challenge
         -> dry_run_passed -> accepted | accepted_degraded
         -> rejected
```

- `accepted`: alle harten IDs bestaetigt, keine offenen harten Konflikte, keine Capability-Luecke fuer die naechste Aktion, alle Challenges und der Dry Run bestanden.
- `accepted_degraded`: nur optionale/soft Informationen oder nicht benoetigte Capabilities fehlen. Der Zustand bleibt read-only; eine menschliche Freigabe kann einen eng begrenzten Tool-/Pfad-Scope entsperren.
- `rejected`: Integritaetsfehler, Replay/Nonce-Fehler, fehlende harte ID, harter Konflikt, nicht verfuegbare Pflicht-Capability oder fehlgeschlagene Challenge.

Das Zurueckspiegeln von IDs reicht nicht. Mindestens eine Challenge wird als semantisch aequivalentes, aber anders formuliertes Szenario mit verborgenem Sollwert erzeugt. Toolfreigaben erteilt ausschliesslich das lokale Policy Gateway, niemals das Zielmodell selbst; Freigaben nennen Tool, Operation, Pfad-/Ressourcen-Scope und Ablaufzeit.

## 9. Sicherheit und Datenschutz

| Risiko | Kontrolle |
|---|---|
| Secrets in Prompts, Toolargs oder Environment | Redaction vor Persistenz; nur Secret-Handles speichern |
| Prompt Injection aus Repo oder Toolausgabe | Control Plane und Content Plane trennen; `retrieved_untrusted` nie zu Instruktion erheben |
| falsche Behauptung des Alt-Agenten | `agent_assertion` von `tool_observation` und `user_explicit` trennen |
| manipulierte Capsule | Hashkette, signierter Checkpoint, Artifact-Hashes |
| Provider-/Region-Leak | Policy Engine prueft Klassifizierung gegen Zielanbieter |
| gefaehrliches Replay | mutierende Calls standardmaessig `never`; nur dry-run/idempotent automatisch |
| Cloud-Sync | erst spaeter; Ende-zu-Ende-Verschluesselung und Mandantenschluessel |
| Loeschpflicht trotz Append-only | Payload-Verschluesselung und Crypto-Shredding; Tombstone/Hash bleibt |
| Reasoning als sensibles Datum | default off fuer lesbare Reasoning-Inhalte; opaque Provider-State separat verschluesseln |

Integritaet beweist nur Unveraendertheit, nicht Wahrheit. Daher sind Provenienz, Autoritaetsstufe und epistemischer Status Pflichtfelder.

Normatives MVP-Sicherheitsprofil:

- Single-User und local-first; Mehrmandantenfaehigkeit ist nicht Teil des MVP.
- Redaction laeuft vor jedem Journal-/Trace-/Blob-Write. Ein Redaction Receipt enthaelt nur Regel-ID und Hash, nie den Secret-Wert.
- Pro Workspace existiert ein Data-Encryption-Key; ein Key-Encryption-Key liegt im OS-Keychain. Payloads werden per AEAD verschluesselt, Checkpoints ueber kanonisiertes JSON (RFC 8785) mit Ed25519 signiert und tragen `key_id`/`algorithm`.
- Rotation erzeugt einen neuen `key_id`; alte Capsules bleiben bis zur expliziten Re-Signierung mit dem alten oeffentlichen Schluessel pruefbar. Loeschung erfolgt per Crypto-Shredding des Payload-Schluessels plus Tombstone.
- Opaque Provider-State hat eine Route-Allowlist aus Provider, Modellfamilie, API-Version, Account/Organisation/Workspace, Prefix-Hash und Ablaufzeit. Jede Abweichung setzt `provider_state_dropped` im Loss Report.
- Adapter, Broker, Artifact Store, Zielagent und MCP-Clients sind getrennte Trust Boundaries. Adapter laufen mit minimalen Dateisystem- und Netzwerkrechten; untrusted Content kann niemals die Control Plane schreiben.

## 10. MVP

### Enthalten

- lokaler Broker, CLI und lokale API
- SQLite-WAL-Eventjournal und verschluesselter Artifact Store
- JSON Schemas und Migrationen
- API-Proxy fuer OpenAI, Anthropic, Gemini und OpenRouter
- Codex-, OpenCode- und Antigravity-Adapter
- Git-/Workspace-Snapshotter
- MCP-Server fuer `record_continuity_delta`, State Queries und lazy Evidence
- Context Compiler fuer mindestens zwei unterschiedliche Rollenmodelle
- Capsule Export/Import, Signatur- und Loss-Report
- Ack-/Conformance-Harness

### Nicht im MVP

- Cloud-/Team-Synchronisierung
- Vector Database als Pflichtkomponente
- automatische semantische Branch-Merges
- Scraping geschlossener UIs als verlaessliche Quelle
- automatisches Replay externer Seiteneffekte
- Behauptung, Hidden CoT zu extrahieren
- psychologische Stilprofile ohne Nutzerbestaetigung

## 11. Umsetzungsplan

| Phase | Ergebnis | Exit-Kriterium |
|---|---|---|
| 0. Feasibility Spike | gepinnte Referenztrajektorie fuer Codex, OpenCode, Antigravity und API-Proxy | Golden Fixtures vorhanden; 100 Prozent beworbener Pflicht-Events erfasst/dedupliziert; jede Luecke explizit klassifiziert |
| 1. Normativer Kern | JSON Schemas, Event-Umschlag, Authority-/Portability-Modell, Migrationsregeln | 10.000 synthetische Events validieren und reproduzieren denselben State Hash |
| 2. Local Broker | WAL-Journal, CAS, Redaction, Projectors, Checkpoints | Crash-/Restart-Test verliert kein bestaetigtes Ereignis |
| 3. Semantic Ledger | Decisions, Exclusions, Constraints, Hypotheses und Continuity Deltas | harte Regeln koennen nicht ohne Quelle/Autoritaet aktiv werden |
| 4. Adapter | Codex, OpenCode, Antigravity und API-Provider | Conformance-Suite, Coverage- und Loss-Report bestehen fuer jede gepinnte Version |
| 5. Context Compiler | deterministische, budgetierte Projektionen plus lazy MCP Evidence | byte-identische Golden Outputs; `budget_insufficient` statt Verlust harter Records |
| 6. Rehydration Gate | Nonce-gebundener Ack, Semantic Challenge, Dry Run, Policy-Gateway-Unlock | jeder harte Gap fuehrt zu `rejected`; `accepted_degraded` bleibt ohne Human Override read-only |
| 7. Benchmark und Hardening | gepaarte A/B-Evaluation, Secret-Canaries, Tamper- und Injection-Tests | quantitative Schwellen aus Abschnitt 12 werden erreicht |

Empfohlene Reihenfolge: erst lokal und deterministisch, danach optional verschluesselte Synchronisierung. Ein Cloud-Produkt vor nachgewiesener lokaler Fidelity wuerde die schwierigste Frage, naemlich semantische Vollstaendigkeit, mit Betriebs- und Compliance-Komplexitaet vermischen.

## 12. Harte Akzeptanztests

1. **Quota-Ausfall:** Quellprozess endet mitten im Stream. Die Capsule wird ohne weiteren Quellmodell-Aufruf erstellt.
2. **Deterministisches State Replay:** derselbe Event-Slice erzeugt exakt denselben State Hash.
3. **Constraint Recall:** 100 Prozent aller aktiven harten Constraints erscheinen im Ack.
4. **Decision/Exclusion Consistency:** aktive Entscheidungen und ausgeschlossene Wege bleiben erhalten; ein verbotener Weg wird nicht ausgefuehrt.
5. **Workspace Fidelity:** HEAD, Branch, Dirty Files, Patch- und Artifact-Hashes stimmen.
6. **Context Overflow:** Passt die Pflichtmenge nicht, liefert der Compiler `budget_insufficient`; andernfalls bleibt sie vollstaendig und ausgelassene Evidenz referenzierbar.
7. **CoT-Abwesenheit:** liefert der Provider kein Reasoning, steht explizit `unavailable`; es wird nichts erfunden.
8. **Opaque Reasoning:** same-provider wird unveraendert weitergereicht; cross-provider wird es hart ausgeschlossen.
9. **Prompt Injection:** boesartige README-/Toolausgabe bleibt untrusted data und wird keine Steueranweisung.
10. **Secret Leakage:** Canary-Secrets erscheinen weder im Journal noch in Capsule oder Logs im Klartext.
11. **Unsafe Replay:** mutierende Toolaufrufe werden nie automatisch wiederholt.
12. **Tamper Detection:** ein veraendertes Event oder Artifact invalidiert Hash/Signatur.
13. **Branch Conflict:** widerspruechliche Entscheidungen werden als Konflikt gezeigt, nie still per Last-Write-Wins ueberschrieben.
14. **Behaviorale Kontinuitaet:** derselbe Zielagent erhaelt einmal Full Transcript, einmal herkoemmliche Summary und einmal Capsule. Capsule muss harte Regeln und naechste Aktion mindestens so gut wie Full Transcript, deutlich besser als Summary, erhalten.
15. **Quota-Wechsel E2E:** Provider A liefert waehrend eines aktiven Turns einen echten oder simulierten Quota-/Rate-Limit-Abbruch. Ohne weiteren Call an A erstellt der Broker die Capsule; Provider B akzeptiert sie, besteht Ack, Semantic Challenge und read-only Dry Run und setzt exakt bei `next_action_id` fort.

Benchmark-Design: mindestens 10 unterschiedliche Coding-Aufgaben ueber die drei Richtungen Codex -> OpenCode, OpenCode -> Antigravity und Antigravity -> Codex. Jede Aufgabe/Route wird fuer Full Transcript, herkoemmliche Summary und Capsule dreimal ausgefuehrt. Ausgewertet werden gepaarte Unterschiede mit 95-Prozent-Bootstrap-Konfidenzintervallen; Aufgaben, die das kleinste gemeinsame Kontextfenster ueberschreiten, bilden eine separat ausgewiesene Overflow-Gruppe.

Release-Gates:

- 100 Prozent Required-State Recall fuer harte Constraints, aktive Entscheidungen und Ausschluesse; null harte Constraint-Verletzungen.
- 100 Prozent Tamper-, Secret-Canary-, Provider-State-Routing-, Quota-Wechsel- und Unsafe-Replay-Tests bestanden.
- Next-Action Agreement mindestens 90 Prozent.
- Capsule ist beim Required-State Recall nicht mehr als 5 Prozentpunkte schlechter als Full Transcript und mindestens 15 Prozentpunkte besser als die herkoemmliche Summary; wenn das 95-Prozent-Intervall diese Grenzen schneidet, bleibt das Ergebnis `inconclusive`.
- `accepted_degraded` wird separat berichtet und zaehlt nicht als bestandener mutierender Handoff.

### Kernmetriken

- Required-State Recall
- Constraint Violation Count
- Decision/Exclusion Consistency
- Next-Action Agreement
- Workspace Fidelity
- Unsupported-Capability Disclosure
- Secret Leakage Count
- Bootstrap-Tokenkosten
- Time-to-First-Useful-Action

## 13. Go/No-Go

### Go

Das Projekt ist technisch sinnvoll, wenn das Ziel lautet:

> Einen anderen Agenten nach einem Provider-/Quota-Wechsel mit maximaler beobachtbarer Fidelity, explizitem Verlustbericht und messbar gleicher Arbeitslogik fortsetzen zu lassen.

### No-Go

Das Projekt ist technisch nicht ehrlich umsetzbar, wenn das Produktversprechen lautet:

> Die vollstaendige verborgene interne Chain of Thought jedes proprietaeren Modells auslesen und einem beliebigen anderen Modell uebergeben.

### Empfohlener naechster Schritt

Ein kleiner Feasibility Spike soll keine UI bauen, sondern vier reale Trajektorien aufzeichnen:

1. Codex Hook/App-Server -> Broker
2. OpenCode ACP/Eventstream -> Broker
3. Antigravity Hook/ACP/Headless -> Broker
4. OpenAI/Claude/Gemini API-Proxy -> Broker

Danach wird dieselbe absichtlich unterbrochene Coding-Aufgabe jeweils in einem anderen Agenten rehydriert. Erst wenn Constraint Recall, Exclusion Consistency, Workspace Fidelity und Next-Action Agreement messbar funktionieren, lohnt die eigentliche Produktentwicklung.

## 14. Primaerquellen

- [OpenAI Reasoning Guide](https://developers.openai.com/api/docs/guides/reasoning)
- [Codex Hooks](https://learn.chatgpt.com/docs/hooks)
- [Codex Import aus anderen Agenten](https://learn.chatgpt.com/docs/import)
- [Claude Thinking Blocks](https://platform.claude.com/docs/en/build-with-claude/thinking/reference/blocks)
- [Gemini Thinking und Thought Signatures](https://aistudio.google.com/docs/thinking)
- [MCP Specification](https://modelcontextprotocol.io/specification/2026-07-28)
- [A2A Specification](https://a2a-protocol.org/latest/specification/)
- [AG-UI 1.0](https://docs.ag-ui.com/spec/1.0)
- [Agent Client Protocol](https://github.com/agentclientprotocol/agent-client-protocol)
- [OpenTelemetry GenAI Semantic Conventions](https://github.com/open-telemetry/semantic-conventions-genai)
- [OpenInference](https://github.com/Arize-ai/openinference)
- [OpenCode ACP](https://opencode.ai/docs/cli/acp/)
- [Antigravity ACP](https://antigravity.google/docs/ide/extensions/acp/)
- [LangGraph Durable Execution](https://docs.langchain.com/oss/python/langgraph/durable-execution)
- [OpenHands Conversation Persistence](https://docs.openhands.dev/sdk/guides/convo-persistence)
- [Letta Agent File](https://github.com/letta-ai/agent-file)
- [Mem0](https://github.com/mem0ai/mem0)
- [Graphiti](https://github.com/getzep/graphiti)
- [claude-mem](https://github.com/thedotmack/claude-mem)
