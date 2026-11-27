# SANA Authorization Engine

## Security decision model

The canonical Identity + Organization Membership + scoped Role Assignment model is
the primary authorization source for every account that has an IdentityUserAccountLink.
Such accounts never fall back to the legacy user Membership table when the canonical
check denies access. Accounts without an identity link retain the legacy permission
path temporarily for migration compatibility.

## Evaluation order

1. Validate active Identity and Organization.
2. Validate that a requested branch exists, is active, and belongs to the selected organization.
3. Require an active OrganizationMembership.
4. Resolve a current role assignment and role-permission grant. Organization-wide
   assignments can cover a branch; branch assignments cannot cover organization-wide
   requests or another branch.
5. If no direct role grant exists, consider an approved, active, time-bounded
   delegation. The delegator must still hold the same permission in the requested scope.
6. Apply active organization/global policy rules. Explicit deny rules override RBAC
   and delegation grants. Policy allow rules cannot elevate permissions beyond RBAC.
7. Write an access decision audit record in the same transaction.

## Policy condition language

Conditions are JSON objects evaluated against a fixed context: identity_id,
organization_id, branch_id, resource_type, resource_id, plus explicitly supplied
attributes. Supported operators: $eq, $ne, $in, $not_in, $exists, $gte, and $lte.
Unknown fields, operators, malformed structures, and invalid comparisons fail closed.
Expressions, Python, SQL, and arbitrary code are never run.

## Delegation constraints

A delegation only contributes a permission when it is approved, active, within its
validity interval, tied to the delegate's active organization membership, and the
delegator still holds that same permission in the requested scope. This prevents a
delegation from expanding the delegator's current rights.


## Administrative operations

The access-control administration service provides role assignment, delegation
creation, approval, and revocation. Role assignment requires the actor to hold
the dedicated assignment permission and every permission contained in the target
role at the requested scope. System roles additionally require the system-role
assignment permission. Delegations are created pending approval, cannot be
self-delegated or self-approved, and are revalidated against the delegator's
current direct permissions at approval time. Only the delegator or a separately
authorized manager may revoke a delegation.
