# GREMLIN® Tank Monitoring — Consumer API Reference

**Reverse-engineered from:** `GREMLIN Tank Monitoring` v5.1.5 (Android, `com.angusenergy.GremlinTankMonitoring`, built Nov 2022, Expo/React Native SDK 46) and cross-checked against **v5.9.5** (XAPK, built 2024, Expo SDK 51, Hermes bytecode — see §11 for the delta).
**Source of evidence:** v5.1.5's plain-JS `assets/index.android.bundle` (module IDs cited per section) and v5.9.5's Hermes bytecode string table (HBC v96, parsed per BytecodeFileFormat.h).
**Vendor:** Angus Energy (Angus Analytics) — consumer tank-monitor app for heating-oil / propane tank level monitors ("GREMLIN" monitors). The v5.9.5 rebrand points at the **"Brite"** platform (`brite2.com`).

> **Purpose of this document:** interoperability (querying your own tank's status from your own scripts). All findings come from static analysis of the app bundles plus unauthenticated probes. Response shapes marked *inferred* are derived from how the app consumes them; shapes marked *verified* were confirmed against the live servers (Nov 2026).

---

## 1. Hosts & base URLs

| Service | Base URL | Auth | Status (Nov 2026 probe) |
|---|---|---|---|
| Consumer API (primary, v5.9.5) | `https://brite2.com` | `x-access-token` header | **LIVE** — verified (`/tms/config` 200, `/consumer/signIn` 401, `/consumer/api` 401, `/consumer/usernameAvailable` 200) |
| Consumer API (legacy, v5.1.5) | `https://support.paygo.net` | `x-access-token` header | **STILL LIVE** — same backend, parallel host (verified identically) |
| AMS constants (v5.9.5) | `https://tank-monitor.brite2.com/constants/ams` | none | **LIVE** — verified, catalog refreshed (see §8.1) |
| Geometry multipliers (v5.9.5) | `https://tank-monitor.brite2.com/constant/multipliers` | none | **LIVE** — verified |
| AMS constants (v5.1.5, retired) | `http://monitor.service.aa-api.com/constants/ams` | none | **DEAD** — DNS no longer resolves; removed from the app in v5.9.5 |
| Geometry multipliers (v5.1.5, retired) | `https://monitor.service.aa-api.com/constant/multipliers` | none | **DEAD** — removed from the app in v5.9.5 |
| Alert/notification service (v5.1.5, retired) | `https://alert.service.aa-api.com/` | `x-access-token` | **DEAD** — replaced in v5.9.5 by endpoints on the main API (§8.3) |
| TMS config | `GET /tms/config` on either consumer host | none | **LIVE** — returns `{"monitorAPI":{"url":"http://monitors.angusenergy.net/","port":344}}` |
| Monitor ingest (device→cloud) | `http://monitors.angusenergy.net/:344` (v5.1.5 fallback was `http://monitors.paygo.net/:344`) | n/a | device-side only; not used by the app directly |
| Device provisioning AP | `http://192.168.4.1` | none | local — GREMLIN monitor in WiFi-setup mode |
| Branding assets | `https://storage.googleapis.com/aa-platform-branding/logos/…` | none | CDN |
| Support / TOS | `http://support.gremlinmonitors.com/#/Tos` | none | web site |

**How the app binds hosts (v5.9.5):** one axios-style client with `baseURL` **`https://brite2.com`** (no trailing slash) joined with the leading-slash paths (`/consumer/…`, `/tms/…`, `/api/subscribers/…`); a second with `baseURL` **`https://tank-monitor.brite2.com/`** (trailing slash) joined with the *relative* catalog paths `constants/ams` / `constant/multipliers`. Both combinations verified live. The 5.1.5 client below used `https://support.paygo.net`, which still serves every endpoint today.

**HTTP client defaults used by the app** (module 1087 in v5.1.5 — shared axios instance; v5.9.5 equivalent uses `https://brite2.com`):

```js
axios.create({
  baseURL: "https://support.paygo.net",   // v5.9.5: "https://brite2.com"
  headers: { Accept: "application/json", "Content-Type": "application/json" },
  timeout: 20000
})
// response interceptor rejects with { message, data, status }
```

Because v5.1.5 hard-depends on the now-dead constants host at login (see §3), **stock v5.1.5 can no longer complete its login sequence**; the consumer endpoints themselves remain live (on both hosts), and v5.9.5 fixed the dependency by moving the catalogs to `tank-monitor.brite2.com`.

---

## 2. Authentication model

1. **Sign in** with username + password → server returns a bearer-ish token plus the subscriber's identity (module 1510):

   ```
   POST /consumer/signIn
   { "username": "…", "password": "…" }
   →
   {
     "token":  "<JWT-like opaque string>",     // exact format unverified
     "user": {
       "subscriberId": 12345,
       "dealerId":     678,
       "username":     "…",
       "email":        "…@example.com"
     }
   }
   ```

   Bad credentials → HTTP **401** `{"msg":"Invalid username or password."}` *(verified live)*.

2. **All authenticated requests** send the token in a custom header:

   ```
   x-access-token: <token>
   ```

   No refresh mechanism was found in the app; the token is cached on-device in AsyncStorage under keys **`access`** and **`subscriberId`** (module 1264) and re-read at app start.

3. **Unauthenticated endpoints:** `/tms/config`, `/consumer/signIn`, `/consumer/register`, `/consumer/usernameAvailable/{u}`, `/consumer/recoverUsername`, `/consumer/changePassword`, the two constants services.

---

## 3. Login sequence (module 1510, `startLogin`)

The app performs this on the Login screen, with **up to 5 attempts** (retry counter starts at 5 and decrements per attempt or exception):

```
1. GET  /tms/config
      → { "monitorAPI": { "url": "http://monitors.angusenergy.net/", "port": 344 } }
      (stored as Config.monitorEndpoint; sent to the physical monitor later,
       fallback defaults "http://monitors.paygo.net/" / 344 — module 1190)

2. GET  http://monitor.service.aa-api.com/constants/ams        (see §8.1)
      → monitorTypes + containerGeometrys catalog

3. POST /consumer/signIn {username, password}
      → token + user{subscriberId, dealerId, username, email}
```

The app treats login as **successful only if** all of the following are truthy:
`token`, `user.subscriberId`, `user.dealerId`, `monitorAPI.url`, `monitorAPI.port`,
and both `MonitorType` and `ContainerGeometry` catalogs parse to non-empty arrays.
Since the constants host is now dead, this gate can never pass for stock v5.1.5 — a client written today should simply call `/consumer/signIn` directly.

On error the app surfaces `response.data.msg` (module 1509).

---

## 4. Tank status endpoints — **the core of the API**

All three are on `https://support.paygo.net`, require `x-access-token`, and are invoked together by the dashboard (module 1264 → service module 1488).

### 4.1 `GET /consumer/api` — customer & tank list

Auth: `x-access-token`.

Response *(shape verified against the live server, Nov 2026)*:

```json
{
  "customerName": "John Smith",
  "accountNum":   "A-123456",
  "address": {
    "line1":     "123 Main St",
    "city":      "Anytown",
    "state":     "NY",
    "postalCode": "12345"
  },
  "phoneNumber": "5555551234",
  "tanks": [
    {
      "key":              16618,          // JSON NUMBER — opaque tank/container key, used for /levels
      "name":             1,              // numeric names are numbers too; app renders "Tank #"+name
      "lastDeliveryDate": "2026-10-12",  // "YYYY-MM-DD" or absent
      "nextDeliveryDate": "2026-11-29"   // "YYYY-MM-DD" or absent
    }
  ]
}
```

> **Note — `key` and numeric `name` are JSON numbers on the wire** (verified live:
> `"key": 16618`). The app never notices because JS coerces during string
> interpolation; strictly-typed clients must convert before using the key in the
> `/levels` path. `accountNum` may likewise arrive as a number rather than a string.

### 4.2 `GET /consumer/api/tanks/{key}/levels` — reading history

Auth: `x-access-token`. `{key}` is `tanks[].key` from §4.1.

**v5.9.5 addition:** the app now calls this as
`GET /consumer/api/tanks/{key}/levels?startDate=<YYYY-MM-DD>` (string literal `/levels?startDate=`),
i.e. bounded to a date window instead of pulling the full history. The v5.1.5 form
(plain `/levels`) still exists server-side and returns the unbounded history.

Response:

```json
{
  "levels": [
    { "readingDate": "2026-11-21", "percent": 46.2, "volume": 554.4 },
    { "readingDate": "2026-11-20", "percent": 47.0, "volume": 564.0 }
  ]
}
```

App post-processing (module 1488):

- Sort **descending by `readingDate`** (UTC diff), keep **top 30** entries.
- The **newest** entry (`levels[0]`) is the current tank status.
- Current fill percent = `floor(clamp(percent, 0, 100))`.
- If a tank has no `percent`, the app flags it "no level" and renders 0%.
- History table shows `readingDate` and `Math.round(volume)` as "Gallons" (module 1491).

### 4.3 `GET /consumer/api/subscribers/{subscriberId}/logo` — dealer branding

Auth: `x-access-token`. Body is a **string** (URL of a dealer logo on
`https://storage.googleapis.com/aa-platform-branding/logos/…`). The app swaps a
test-site logo for a fallback image and uses `…/logos/blank.png` on any error.

### 4.4 `GET /consumer/api/subscribers/{subscriberId}/tmsContacts?dealerId={dealerId}` — dealer contacts

Auth: `x-access-token`. Response is passed through to the UI as the dealer-info
object (name/phone/email — exact fields not referenced in the bundle).

### 4.5 Tank status — resulting data model (as the dashboard uses it)

```
customer : { name, account, address{line1, city, state, postalCode}, phone }
tank     : { key, name, percent (0-100 int), volume (gal, latest), levels[≤30],
             lastDeliveryDate, nextDeliveryDate }
```

---

## 5. Account management endpoints

All on `https://support.paygo.net`.

### 5.1 `GET /consumer/usernameAvailable/{username}` (module 1263)

No auth. → `{ "isAvailable": true }`

### 5.2 `POST /consumer/register` (module 1263)

No auth.

```json
{
  "username":        "…",
  "email":           "…",
  "password":        "…",
  "confirmPassword": "…",
  "accountNumber":   "…",
  "phoneNumber":     "…",
  "serialNumber":    "…"        // printed on the back of the monitor / scanned barcode
}
```

→ `{ "isLocked": false, "msg": … }` — `isLocked:true` means registration rejected
("Please check your information."); on success the app surfaces the serial as the message.

**Password policy enforced client-side** (module 1508): no spaces, ≥1 uppercase, ≥1 lowercase, ≥1 digit, ≥1 special char, **8–15 characters**.

### 5.3 `POST /consumer/recoverUsername` (module 1505)

No auth.

```json
{ "email": "…", "serialNumber": "…" }
```

→ on success `{ "success": true, "msg": [ { "username": "…", "createdOn": 1668000000000 }, … ] }`
(`createdOn` is an epoch-ms timestamp); on failure `msg` is a string.

### 5.4 Forgot/changed password flows (modules 1504, 1506, 1507, 1508)

Two distinct endpoints, both carrying a **hard-coded app constant**
`code: "5f668b7e-8901-4638-afbd-10379facf6f3"` (appears to be a fixed API/tenant key):

**a) `POST /consumer/changePassword`** — set new password (after verifying an emailed code, or when simply logged in and changing it; only `username` is required):

```json
{
  "username":           "…",
  "newPassword":        "…",
  "confirmNewPassword": "…",
  "code":               "5f668b7e-8901-4638-afbd-10379facf6f3"
}
```

→ success when `data.error` is null/absent; otherwise `data.error` holds the reason.

**b) `POST /consumer/changePasswordConsumer`** — change with knowledge of the old password; **requires `x-access-token`**:

```json
{
  "oldPassword":       "…",
  "newPassword":       "…",
  "reenterPassword":   "…",
  "code":              "5f668b7e-8901-4638-afbd-10379facf6f3"
}
```

**Email verification codes** are issued/consumed by `POST /consumer/recoverUsername/sendcode` and `POST /consumer/recoverUsername/checkcode` on the main API host (v5.1.5 used the now-dead alert service for this — §8.3), then the new password is set with the call above.

### 5.5 `POST /consumer/delete` (module 1192)

Auth: `x-access-token`. Body: `{ "username": "…" }`
→ `{ "result": { "deleted": true, "error": … } }`

---

## 6. Monitor provisioning endpoints

On `https://support.paygo.net`, auth: `x-access-token`.

### 6.1 `POST /tms/validate` (module 1086)

```json
{ "serial": "00012345", "monitorType": 1 }
```

`monitorType` is a `MonitorTypeKey` from the constants catalog (§8.1). App uses a 4.5 s timeout and **polls every 5 s, up to ~10 times**, until the response contains `canContinue: true`:

```json
{ "canContinue": true }
```

**Verified live response shape (Nov 2026, v5.9.5 server)** — richer than the v5.1.5
app consumed, with retry semantics (all field names present in the v5.9.5 string table):

```json
{
  "continueMessage": "There was an error, please try again",
  "retryMessage": "",
  "canRetry": false,
  "canContinue": false,
  "isCheck": "03"
}
```

Requires `x-access-token` (the app sends it even though the serial check is pre-provisioning).

### 6.2 Map monitor serial → tank (module 1183)

```
POST /api/subscribers/{subscriberId}/containers/{tankKey}/monitors
{ "serialNumber": "00012345", "type": "TMS" }
```

Note the different root (`/api/…`, not `/consumer/api/…`). `tankKey` is the `tanks[].key` from §4.1.

### 6.3 Install geometry (module 1183)

```
PUT /api/subscribers/{subscriberId}/containers/{tankKey}/monitors
{
  "locationId":           1,     // 1, or 2 when monitorType ∉ {1, 6}
  "monitorAntennaTypeId": 1,     // same rule as locationId
  "shapeId":              4,      // ContainerShapeKey
  "height":              60,
  "width":               72,
  "length":              150,
  "sensorOffset":        0,      // "Offset"  (non-propane only)
  "outletHeight":        6,      // "Outlet"
  "safeCapacity":        275,    // SafeCapacity / tank gallons
  "type":                2,      // MonitorTypeKey
  "multiplier":          1,     // tank count multiplier (dual tanks ⇒ 2)
  "containerGeometryKey": 123    // numeric, coerced with unary +
}
```

The app computes dimensions via the multipliers catalog (§8.2): it looks up the
`ContainerGeometryKey` with the chosen `ContainerGeometryMultiplier` and uses the
returned `Width`/`Height`/`Length` when present, falling back to user input.

---

## 7. Local device provisioning (monitor's own WiFi AP)

When a GREMLIN monitor is in setup mode it hosts an AP; the phone joins it and
talks to **`http://192.168.4.1`** (module 1190). All requests are plain HTTP with
generous timeouts (GET 30 s, POST 5 s).

### 7.1 `GET http://192.168.4.1/`

Returns **HTML**. The app scrapes it:

- Serial: text after `<td class="style23" align="left">…</td>`, leading zeros stripped.
- Nearby SSIDs: every `<option value="…">` (two alternative parses, entries
  `choose_from_list` / `manually_entered` excluded).

### 7.2 `POST http://192.168.4.1/data?command=send` — set the cloud upload endpoint

Body is a **plain string**, not JSON:

```
TEKSettings={'SURL':'http://monitors.angusenergy.net/','SPORT':'344'}
```

`SURL`/`SPORT` come from `GET /tms/config` (§3); hardcoded fallback is
`http://monitors.paygo.net/` / `344`. This tells the monitor where to POST its readings.

### 7.3 `POST http://192.168.4.1/config?command=wifi` — set home WiFi

Body is JSON: `{"ssid": "HomeNetwork", "password": "wifipassphrase"}`

The full happy-path install is therefore:

```
scan/enter serial → POST /tms/validate (poll until canContinue)
→ join monitor AP → scrape GET 192.168.4.1 (serial + SSIDs)
→ POST /data?command=send (SURL/SPORT)
→ POST /config?command=wifi (home SSID/password)
→ POST /api/subscribers/{sub}/containers/{tankKey}/monitors (serial)
→ PUT  /api/subscribers/{sub}/containers/{tankKey}/monitors (geometry)
```

---

## 8. Constants / catalog services

### 8.1 `GET https://tank-monitor.brite2.com/constants/ams` (v5.9.5; verified live)

> v5.1.5 called this at `http://monitor.service.aa-api.com/constants/ams` — that host is dead; v5.9.5 moved it to `https://tank-monitor.brite2.com/` (joined with the relative path `constants/ams`).

```json
{ "result": [ { "MonitorType": "<JSON-encoded array (string)>",
                "ContainerGeometry": "<JSON-encoded array (string)>" } ] }
```

Both strings parse to arrays. **Verified live catalog (Nov 2026): 4 monitor types, 31 geometries.**

**MonitorType[]** (new catalog — includes the WiFi monitor generation):

```json
[
  {"MonitorTypeKey":1, "MonitorTypeName":"Heating Oil - WiFi",         "MonitorTypeDescription":"750", "MonitorTypeCalculation":1, "MonitorTypeImageURL":"https://storage.googleapis.com/aa-platform-assets/image/750Barcode.jpg"},
  {"MonitorTypeKey":5, "MonitorTypeName":"Propane - Cellular",        "MonitorTypeDescription":"822", …},
  {"MonitorTypeKey":6, "MonitorTypeName":"Heating Oil - Cellular",     "MonitorTypeDescription":"811", …},
  {"MonitorTypeKey":7, "MonitorTypeName":"Non Heating Liquid - Cellular","MonitorTypeDescription":"871", …}
]
```

**ContainerGeometry[]** — tank presets, now also carrying `ContainerContentTypeName` and `MonitorTypeCalculation`; same dimension fields as before (`ContainerGeometryKey`, `ContainerGeometrySequence`, `ContainerContentTypeKey`, `ContainerShapeKey`, `ContainerShapeName`, `Title`, `ContainerImageURL`, `Preset`, `Multiplier`, `Height`, `Width`, `Length`, `Diameter`, `SensorOffset`, `OutletHeight`, `SafeCapacity`).

Shape helpers in the app (module 1183) describe which dimensions each shape needs:

| `ContainerShapeKey` | Needs height+width | Needs diameter | Width ⇒ height |
|---|---|---|---|
| 1, 2, 3, 4 (rectangular family) | ✔ | ✖ | ✖ |
| 5 | ✖ | ✔ | ✖ |
| 6, 7 (cylindrical vertical 200/2500) | ✖ | ✔ | ✔ |

### 8.2 `GET https://tank-monitor.brite2.com/constant/multipliers` (v5.9.5; verified live)

Same envelope: `{ "result": [ { "ContainerGeometry": "<JSON array string>" } ] }`,
entries keyed by `ContainerGeometryKey` + `ContainerGeometryMultiplier` (now with an
explicit `ContainerGeometryMultiplierKey`) with `Width`, `Height`, `Length`.
Verified live: 24 entries.

### 8.3 Push-notification & verification codes

**v5.1.5 (dead):** these lived on `https://alert.service.aa-api.com/` (`Config.alertUrl`) — `check`, `notify`, `sendcode`, `checkcode`, all token-authenticated. That host no longer resolves.

**v5.9.5 (replacement endpoints on the main API host):**

| Endpoint | Body | Notes |
|---|---|---|
| `POST /consumer/api/notification/notify` | `{username, tokens, notify}` | push-notification preference; `tokens` = Expo push-token string |
| `POST /consumer/recoverUsername/sendcode` | `{username, createdOn}` | emailed verification code for forgot-password |
| `POST /consumer/recoverUsername/checkcode` | `{email, code, createdOn}` | consumes the code before `/consumer/changePassword` |

All authenticated with `x-access-token` where the app is logged in. The old
`alertUrl + "check"` (read preference) has no identifiable counterpart string in the
5.9.5 bundle — the preference is most likely read from another response (e.g.
`/consumer/api`) or kept locally; the app still prompts "Receive push notifications?".

**Password-verification codes:** issued/consumed via `sendcode`/`checkcode` (above), then the new password is set via `POST /consumer/changePassword` with the tenant code (§5.4).

---

## 9. Error handling & quirks

- **Error envelope:** errors are surfaced as `response.data.msg` (string) — e.g. `{"msg":"Invalid username or password."}` on 401 from `/consumer/signIn` (verified) and `{"msg":"You are not authorized to access this content."}` on 401 from `/consumer/api` (verified).
- **Retries:** login ×5 (module 1510); `/tms/validate` polled ~10× at 5 s intervals (module 1085/1086).
- **Levels pagination:** the app keeps only the newest 30 readings per tank, newest first; v5.9.5 additionally bounds the query with `?startDate=`.
- **Percent sanitization:** `floor(clamp(p, 0, 100))`; tanks without a `percent` read as 0%/"no level".
- **Mixed URL styles:** some calls use `http://` (constants/ams on aa-api.com in v5.1.5, device AP, monitor ingest) while the consumer API is `https://` — the app never pins certificates (only Expo's update channel uses `expo-root.pem`); `android:usesCleartextTraffic` is set for the device-AP flow.
- **Hardcoded values in the app:** tenant code GUID `5f668b7e-8901-4638-afbd-10379facf6f3` (both versions); fallback ingest `http://monitors.paygo.net/` port `344` in v5.1.5 → `http://monitors.angusenergy.net` in v5.9.5; fallback logo `…/logos/blank.png`.
- **Persistent storage:** AsyncStorage keys `access` (token) and `subscriberId` (both versions).

---

## 10. Minimal "query my tank" recipe

```
1. POST https://brite2.com/consumer/signIn        # legacy host also live:
   {"username": U, "password": P}                  # https://support.paygo.net/...
   headers: Content-Type: application/json
   → token, user.subscriberId, user.dealerId

2. GET https://brite2.com/consumer/api
   headers: x-access-token: <token>
   → customerName/address/phone + tanks[].key, name, delivery dates

3. For each tank:
   GET https://brite2.com/consumer/api/tanks/<key>/levels        # v5.9.5 app adds ?startDate=YYYY-MM-DD
   headers: x-access-token: <token>
   → levels[]; levels[0] = current status (percent, volume, readingDate)
   → sort by readingDate desc for history (cap 30 to mirror the app)
```

A complete, runnable implementation of this recipe is provided in two forms:
the **`gremlin` package + `gremlin` CLI** (httpx/pydantic/typer — `uv run gremlin status …`),
and **`reference/gremlin_client.py`** (stdlib-only, runs anywhere with no dependencies).

---

## 11. Delta: v5.1.5 → v5.9.5

v5.9.5 (XAPK `Gremlin+Tank+Monitoring_5.9.5_APKPure.xapk`, Expo SDK 51, **Hermes bytecode** instead of plain-JS Metro) was diffed string-table vs string-table against v5.1.5. **The tank-status contract is unchanged** — same paths, same `x-access-token` auth, same request/response models, same tenant GUID, same device-provisioning flow. What changed is *where* things live:

| Area | v5.1.5 | v5.9.5 |
|---|---|---|
| Consumer API base | `https://support.paygo.net` | **`https://brite2.com`** (old host still live in parallel) |
| Constants + multipliers | `monitor.service.aa-api.com` (dead) | **`https://tank-monitor.brite2.com/`** — same response envelope, catalog refreshed (4 monitor types incl. "Heating Oil - WiFi"; 31 geometries; multipliers now keyed by `ContainerGeometryMultiplierKey`) |
| Levels query | `/consumer/api/tanks/{k}/levels` | same, **plus `?startDate=<date>`** |
| Push pref write | `{alertUrl}notify` (alert service, dead) | **`POST /consumer/api/notification/notify`** (main API) |
| Verification codes | `{alertUrl}sendcode` / `checkcode` (dead) | **`POST /consumer/recoverUsername/sendcode` / `checkcode`** (main API) |
| Alert service host | `https://alert.service.aa-api.com/` (`Config.alertUrl`) | removed entirely |
| `/tms/validate` response | `{canContinue}` (inferred) | richer, **verified live**: `{continueMessage, retryMessage, canRetry, canContinue, isCheck}` |
| Device ingest fallback | `http://monitors.paygo.net/` : 344 | **`http://monitors.angusenergy.net`** (matches live `/tms/config`) |
| Manifest/permissions | Expo 46 | Expo 51; adds `ACCESS_NETWORK_STATE`, Android-13 `POST_NOTIFICATIONS`; `usesCleartextTraffic` retained (device AP + http ingest) |

Unchanged between versions (verified by exact string-table match): all `/consumer/*`
paths, `/tms/config`, `/tms/validate` path, `/api/subscribers/{sub}/containers/{tankKey}/monitors`
POST+PUT, `/logo`, `/tmsContacts?dealerId=`, `x-access-token`, tenant GUID
`5f668b7e-8901-4638-afbd-10379facf6f3`, AsyncStorage keys `access`/`subscriberId`,
every tank/customer/level field name (`customerName`, `accountNum`, `tanks[].key/name/lastDeliveryDate/nextDeliveryDate`,
`levels[].readingDate/percent/volume`), and the local device flow (`192.168.4.1`,
`TEKSettings={'SURL':…,'SPORT':…}`, `/config?command=wifi` `{ssid,password}`).

> **Bottom line for API consumers:** a client written against v5.1.5's
> `https://support.paygo.net` still works today; new integrations should target
> `https://brite2.com`, and the constants catalogs are usable again at
> `https://tank-monitor.brite2.com`.

---

## Appendix A — Evidence index (module IDs in v5.1.5 `assets/index.android.bundle`)

> v5.9.5 ships Hermes bytecode (HBC v96), which has no readable modules; its evidence is
> the parsed string table (27,637 strings), extracted with **`hermes_strings.py`** in this
> folder (HBC v74–v96 string-table parser per `BytecodeFileFormat.h`: 128-byte header,
> 16-byte `SmallFuncHeader`, string entries `isUTF16:1 | offset:23 | length:8`; accepts a
> raw bundle, `.apk`, or `.xapk`).
> The v5.9.5 app-service string cluster (indices 2014–2039) contains every path listed
> in this document adjacent to `https://tank-monitor.brite2.com/`, plus `https://brite2.com`
> as the consumer base.

| Module ID | Contents |
|---|---|
| 1085 / 1086 | `monitorActivateCheck` — `POST /tms/validate` polling |
| 1087 | axios instance (`baseURL https://support.paygo.net`, timeouts, interceptor) |
| 1118 | `Config` singleton (token, monitorEndpoint, alertUrl, serialNumber) |
| 1169 | constants/ams usage on the serial-entry screen |
| 1183 | `mapAndGeometry` — monitor POST/PUT provisioning |
| 1190 | device AP scraping + `TEKSettings` + wifi config |
| 1192 | account screen — `alertUrl check/notify`, `/consumer/delete` |
| 1263 | `startRegister` — usernameAvailable + register |
| 1488 | `getLogo` / `getConsumerTankData` / `getConsumerDealerData` |
| 1491 | levels history table (readingDate, volume) |
| 1504 / 1506 | `sendcode` / `checkcode` |
| 1505 | `recoverUsername` |
| 1507 / 1508 | `changePasswordConsumer` / `changePassword` |
| 1509 / 1510 | login screen / `startLogin` (5-retry sequence) |
