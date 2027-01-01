# CI state reader

This optional example binds the OIDC subject to one exact repository branch. It grants state reads and DynamoDB locking. The legacy bootstrap role remains at its original resource address with explicit denial. Review all existing role consumers before any deployment. Provider read permissions, protected writer identities and ETL roles are separate. See [the workflow guide](../../USAGE.md).
