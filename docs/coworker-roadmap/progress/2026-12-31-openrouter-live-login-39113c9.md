# Free Chat replies and live workspace continuity

## Task contract

Base main at 39113c96b038f9a69857830b3470d89a23a46e10. Preserve the current
workspace, existing Supabase account, production configuration and Render Free
plan. Keep the free-only access checks, single dispatch, bounded response
validation, provider isolation, quota accounting and server-held keys.

## Implementation

OpenRouter previously passed the complete-response check but failed two live
stream attempts. Use one bounded JSON completion and expose only validated
text through the existing browser event stream. Log only a failure category
or HTTP status. Preserve zero pricing constraints, the free router and no
provider fallback on the same message. Gemini remains the default.

The temporary profile is confined to the approved ali production project,
repository and main branch. Its two hosting settings are SHUDDHO_LIVE_PILOT
(ali-free-v1) and SHUDDHO_LIVE_PILOT_PUBLISHABLE_KEY (public browser key for
the existing workspace). Original production values remain in place and
must still pass preflight. No new authorization or subscription is granted.
Google returns to the existing exact /coworker path. The originating tab
retains the flow identifier and a sanitized destination for up to ten minutes.
The SDK continues to perform PKCE and own the verifier and session.

## Verification and operation

Run the provider pool, routing, qualification and staging supervisor suites,
web-editor unit tests, browser authentication tests and the production build.
Verify the resulting public endpoints, existing login, provider receipts and
worker revision. Record hosted results and final CI on the PR.

Retain the previous working frontend for rollback. Remove both profile
settings and rebuild only after independently verifying the new production
identity, workspace and account migration. No account migration, paid work,
permanent quota increase or general production qualification is included.
