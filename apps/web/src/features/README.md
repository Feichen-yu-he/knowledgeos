# Feature boundaries

Feature modules follow the Sprint 0 domain split. `auth` owns the login API adapter, current-user state, experience gate and logout flow. `knowledge-base` and `documents` contain prop-driven presentation components and local UI ViewModels; `operations` contains the existing backend health check. Other folders reserve stable ownership boundaries for later sprints.

- `auth`: identity and session state.
- `chat`: streaming answers, history and feedback (later phase).
- `citation`: source cards and document positioning (later phase).
- `knowledge-base`: knowledge-space management.
- `documents`: upload, processing state, versions and retries.
- `admin`: users, organizations, roles and permissions.
- `operations`: task state and operational status.

`AuthGate` improves navigation and loading behavior only. It is not a security boundary: authentication, tenant isolation, roles, knowledge-base membership and resource authorization must always be enforced by the backend.
