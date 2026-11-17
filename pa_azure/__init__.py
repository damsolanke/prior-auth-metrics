"""Azure glue for the prior authorization metrics job.

Everything that talks to Azure SQL Database or Blob Storage lives here. The
calculations themselves are in the ``metrics`` package, which has no Azure
dependencies.
"""
