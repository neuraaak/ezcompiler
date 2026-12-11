# TODO

## EzCompiler audit follow-up

Findings from the review of commit `77e27b2`. Track progress in the linked issues.

### Blocking

- [ ] Publish can relabel a stale archive as a new release · 01-ARCH-001 · [#40](https://github.com/neuraaak/ezcompiler/issues/40)

### Major

- [ ] Resolve onefile mode consistently across compiler entry points · 01-ARCH-002 · [#39](https://github.com/neuraaak/ezcompiler/issues/39)
- [ ] Add Python 3.15 to the Windows and Ubuntu CI matrix · 01-CONF-001 · [#46](https://github.com/neuraaak/ezcompiler/issues/46)
- [ ] Verify the version tag commit before publishing to PyPI · 01-CONF-003 · [#47](https://github.com/neuraaak/ezcompiler/issues/47)
- [ ] Stream HTTP artifact transfers instead of buffering entire files · 01-PERF-001 · [#45](https://github.com/neuraaak/ezcompiler/issues/45)
- [ ] Bound subprocess output and provide a compiler timeout · 01-PERF-002 · [#44](https://github.com/neuraaak/ezcompiler/issues/44)
- [ ] Reject invalid top-level values in YAML and JSON configuration · 01-QUAL-001 · [#43](https://github.com/neuraaak/ezcompiler/issues/43)
- [ ] Report a missing explicitly selected TOML file · 01-QUAL-002 · [#41](https://github.com/neuraaak/ezcompiler/issues/41)
- [ ] Isolate the user log directory in the TUF integration test · 01-QUAL-003 · [#42](https://github.com/neuraaak/ezcompiler/issues/42)

### Minor

- [ ] Emit PEP 639 SPDX license metadata in the wheel · 01-CONF-002 · [#48](https://github.com/neuraaak/ezcompiler/issues/48)

### Previously tracked

- [ ] Report when the updater cannot reach the TUF repository · [#34](https://github.com/neuraaak/ezcompiler/issues/34)
- [ ] Remove the dependency audit exception when the upstream pin permits it · [#32](https://github.com/neuraaak/ezcompiler/issues/32)
