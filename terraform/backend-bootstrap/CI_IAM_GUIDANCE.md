# Cloud workflow identity policy

Use the separate reader, writer, ETL runner and publisher identities documented in [the workflow guide](../USAGE.md). Do not reuse the legacy state bootstrap identity. The example reader has no state object mutation grant. Scope write permissions to approved resources and environment subjects. Verify real trust conditions, existing consumers, lock permissions and any KMS access independently before enabling cloud execution.
