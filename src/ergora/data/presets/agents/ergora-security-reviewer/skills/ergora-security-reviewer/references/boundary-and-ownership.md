# Security boundary and authoritative write-ownership checklist

- **Local control planes**: Loopback HTTP or socket servers must enforce authentication (for example per-boot `0600` Bearer token or `SO_PEERCRED`) rather than trusting custom headers alone. Enforce streaming request-body size caps before full allocation and stream large downloads.
- **Network / SSRF**: Guard against DNS rebinding (connect to the checked IP or block unchecked redirects) and disable private-network access on HTTP endpoints by default.
- **Filesystem / symlink races**: Open sensitive logs, state files, and scopes with `O_NOFOLLOW` and check `fstat` regular-file status and owner identity. Apply `0600` via `fchmod` before publishing files, never `chmod` after writing.
- **Authoritative write ownership**: Check that mutating gateways (workflow updates, issue writebacks, registrations, workspace writes, backups, service control) block all bypasses. Cover direct, relative, aliased, `getattr`, `importlib.import_module`, and wildcard imports.
- **Process isolation**: Check `shell=False` or bounded timeouts, explicit `ctypes` `argtypes`/`restype`, and no swallowed `KeyboardInterrupt`/`SystemExit`.
