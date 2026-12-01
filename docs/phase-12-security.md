# Phase 12: Enterprise authentication and authorization

Every data, typed-request, and voice route requires a bearer credential. A replaceable
`AuthenticationProvider` validates it and returns a normalized generic `User` containing user ID,
role IDs, permission IDs, and attributes. Provider classes are selected by
`AUTHENTICATION_PROVIDER=module:Class`; `disabled` is the fail-closed default. Provider options are
environment-configured JSON. Values shaped as `{"$secret":"env:NAME"}` are resolved by the
replaceable `SecretProvider`; the default adapter reads environment variables, while deployments can
provide a vault-backed implementation.

`PolicyAuthorizationService` evaluates configured policies over generic subjects, actions, and
resources. Actions support configured wildcard patterns. Resources can be scoped by resource type,
server, application, ID, and attributes. Policies support allow and deny; explicit deny wins, and
absence of a matching allow denies access. Role and permission names are entirely configuration
values. The same service implements the query-validation `AuthorizationProvider` boundary.

Route handlers authorize the authenticated user and application/resource before invoking the MCP
data service. Typed and transcribed requests share the analytics-submit action before entering the
same text handler. Authorization decisions are audited with identity IDs, action, resource scope,
outcome, and matched policies; bearer credentials and request data are excluded.

Configure policies with `AUTHORIZATION_POLICIES_JSON`, for example an allow policy can name a
deployment role ID, action pattern, and application ID. Keep production policies and provider
credentials in the deployment secret/configuration system. The empty policy list and disabled
identity provider in `.env.example` deny access until the deployment supplies trusted providers and
policies.
