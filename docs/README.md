# Documentation

## Using Documents

- [Documents guide](documents-application.md): installing and starting the app,
  activating the document tools, connecting a model or MCP client, exports, and
  build commands for maintainers.
- [EPUB publishing](epub-export.md): edition choices, notes, navigation, saved
  recipes, validation and the limits of accessibility checks.

## Contributing and understanding the system

- [Contributor setup](../.github/CONTRIBUTING.md) and
  [security reporting](../.github/SECURITY.md).
- [Architecture](architecture.md): how the application, shared source and data
  fit together.
- [Testing](testing.md) and [engineering policy](engineering-policy.md).

## Technical contracts

- [Extraction](extraction-efficiency.md): how pages become a structured document,
  and how results are checked and recovered.
- [Translator](translator.md): source plans, alignment, glossaries, review and
  long-running operations.
- [MCP](mcp-integration-architecture.md): scopes, passive work and resources.
- [Add-on API](addon-api-v1.md) and [updates and recovery](update-and-recovery.md).
- [Content policy](adr/0011-root-bound-ordinary-content-policy.md) and
  [distribution decision](adr/0012-documents-agpl-distribution.md).
- [Revised-source translation projects](adr/0013-revised-source-translation-projects.md)
  (proposed): carrying a translation onto a corrected document.

The component docs describe how the application behaves and the interfaces it
offers. Installation instructions and known limitations of each release are
published with its downloads.
