# AGENTS.md - Contador Oriental

This file provides references to the specification documents for AI agents.

## Specification Files

| File | Description |
|------|-------------|
| [PRODUCT_SPEC.md](AGENTS/PRODUCT_SPEC.md) | App purpose, features, and user flows |
| [ARCHITECTURE_SPEC.md](AGENTS/ARCHITECTURE_SPEC.md) | Tech stack, project structure, patterns |
| [CODING_STANDARDS_SPEC.md](AGENTS/CODING_STANDARDS_SPEC.md) | Code conventions, type hints, error handling |
| [IMPLEMENTATION_SPEC.md](AGENTS/IMPLEMENTATION_SPEC.md) | OCR flow, AI system, database schema |
| [INSTALLMENT_EXPENSES_SPEC.md](AGENTS/INSTALLMENT_EXPENSES_SPEC.md) | Credit card installment tracking feature |
| [ROADMAP_PAGOS_Y_BANCOS.md](AGENTS/ROADMAP_PAGOS_Y_BANCOS.md) | Roadmap de pagos y bancos: principios y fases futuras |
| [SPENDABLE_MARGIN_SPEC.md](AGENTS/SPENDABLE_MARGIN_SPEC.md) | Margen disponible hasta el próximo ingreso y equivalente diario |
| [PWA_SPEC.md](AGENTS/PWA_SPEC.md) | Progressive Web App & mobile/desktop branding spec |
| [LABOR_INCOME_SPEC.md](AGENTS/LABOR_INCOME_SPEC.md) | Uruguayan labor regimes, aguinaldos, and income modes spec |
| [FINE_TUNING_GUIDE.md](AGENTS/FINE_TUNING_GUIDE.md) | Gemma 2:2b Unsloth fine-tuning guide and workflow |
| [openspec/changes/add-multi-currency/specs/currency/spec.md](openspec/changes/add-multi-currency/specs/currency/spec.md) | Multi-currency support (UYU/USD) design rules |
| [.kiro/specs/shared-household-expenses/design.md](.kiro/specs/shared-household-expenses/design.md) | Shared Household Expenses feature design and data structures |
| [SAVINGS_GOALS_SPEC.md](AGENTS/SAVINGS_GOALS_SPEC.md) | Family savings goals, projections, and labor income integration spec |


## Quick Commands

```bash
# Install dependencies
uv sync

# Start Docker services
docker compose up -d

# Run tests
uv run pytest -v

# Lint
uv run ruff check .
uv run ruff format .

# Type check
uv run ty check .

# Fleting CLI
uv run fleting create page <name>
uv run fleting db migrate
uv run fleting db seed
```

## Key References

- See [CODING_STANDARDS_SPEC.md](AGENTS/CODING_STANDARDS_SPEC.md) for error handling patterns
- See [IMPLEMENTATION_SPEC.md](AGENTS/IMPLEMENTATION_SPEC.md) for OCR ticket upload flow
- See [ARCHITECTURE_SPEC.md](AGENTS/ARCHITECTURE_SPEC.md) for database schema
- See [INSTALLMENT_EXPENSES_SPEC.md](AGENTS/INSTALLMENT_EXPENSES_SPEC.md) for installment tracking implementation
- See [Flet Knowledge Base](skills/flet-knowledge-base/SKILL.md) for Flet Web routing gotchas, query params, and deep-link patterns
