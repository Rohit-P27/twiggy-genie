interface ArchitectureLayer {
  readonly label: string;
  readonly title: string;
  readonly description: string;
  readonly status: "Foundation" | "Planned";
}

const ARCHITECTURE_LAYERS: readonly ArchitectureLayer[] = [
  {
    label: "01",
    title: "Twiggy Commerce API",
    description:
      "FastAPI backend owning user accounts, restaurants, menus, dietary and allergen metadata, delivery estimates, carts, and orders.",
    status: "Foundation",
  },
  {
    label: "02",
    title: "Twiggy MCP Server",
    description:
      "Typed Streamable HTTP integration boundary with bearer authentication so external AI assistants use the same commerce operations.",
    status: "Planned",
  },
  {
    label: "03",
    title: "Genie Web Agent",
    description:
      "Conversational web client supporting multi-turn ordering, transparent cart state, explicit confirmation, and order tracking.",
    status: "Planned",
  },
];

export default function HomePage() {
  const appName = process.env.NEXT_PUBLIC_APP_NAME ?? "Twiggy Genie";

  return (
    <div className="min-h-svh flex flex-col">
      <header className="border-b border-[var(--border)] bg-[var(--surface)]/80 backdrop-blur-sm">
        <div className="mx-auto flex max-w-5xl items-center justify-between px-6 py-4">
          <div className="flex items-center gap-2.5">
            <span
              aria-hidden="true"
              className="inline-flex h-8 w-8 items-center justify-center rounded-lg bg-[var(--accent)] text-sm font-bold text-white"
            >
              TG
            </span>
            <span className="text-base font-semibold tracking-tight text-[var(--fg)]">
              {appName}
            </span>
          </div>
          <span className="rounded-full border border-[var(--status-ok-border)] bg-[var(--status-ok-bg)] px-3 py-1 text-xs font-medium text-[var(--status-ok)]">
            Phase 01 &middot; Foundation
          </span>
        </div>
      </header>

      <main
        id="main-content"
        className="mx-auto flex w-full max-w-5xl flex-1 flex-col gap-16 px-6 py-16 sm:py-24"
      >
        <section aria-labelledby="hero-heading" className="max-w-3xl space-y-6">
          <p className="text-sm font-semibold uppercase tracking-widest text-[var(--accent)]">
            AI-native food ordering
          </p>
          <h1
            id="hero-heading"
            className="text-4xl font-bold tracking-tight text-[var(--fg)] sm:text-5xl"
          >
            Twiggy Genie
          </h1>
          <p className="text-lg leading-relaxed text-[var(--fg-muted)] sm:text-xl">
            A food commerce platform engineered so both conversational web
            experiences and external AI assistants operate through one
            authenticated, policy-enforced backend.
          </p>
        </section>

        <section
          aria-labelledby="status-heading"
          className="rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--surface)] p-6 sm:p-8"
        >
          <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <h2
                id="status-heading"
                className="text-lg font-semibold text-[var(--fg)]"
              >
                Foundation Status
              </h2>
              <p className="mt-1 text-sm text-[var(--fg-muted)]">
                Phase 01 establishes the monorepo structure, typed backend
                configuration, health endpoint, strict TypeScript frontend
                shell, and architectural documentation.
              </p>
            </div>
            <dl className="mt-4 flex shrink-0 flex-wrap gap-6 sm:mt-0">
              <div>
                <dt className="text-xs uppercase tracking-wider text-[var(--fg-muted)]">
                  Web Shell
                </dt>
                <dd className="text-sm font-semibold text-[var(--status-ok)]">
                  Ready
                </dd>
              </div>
              <div>
                <dt className="text-xs uppercase tracking-wider text-[var(--fg-muted)]">
                  API Health
                </dt>
                <dd className="font-[var(--font-mono)] text-sm font-semibold text-[var(--fg)]">
                  GET /health
                </dd>
              </div>
            </dl>
          </div>
          <p className="mt-5 rounded-[var(--radius-md)] bg-[var(--surface-muted)] px-4 py-3 text-xs text-[var(--fg-muted)]">
            No authentication, database, restaurant catalog, cart, order, MCP,
            or LLM agent features are active in Phase 01. Those capabilities
            will be implemented in later phases.
          </p>
        </section>

        <section aria-labelledby="architecture-heading" className="space-y-6">
          <div className="space-y-2">
            <h2
              id="architecture-heading"
              className="text-2xl font-semibold tracking-tight text-[var(--fg)]"
            >
              Platform Architecture
            </h2>
            <p className="text-sm text-[var(--fg-muted)]">
              Three connected components planned around shared commerce
              operations.
            </p>
          </div>

          <div className="grid gap-5 md:grid-cols-3">
            {ARCHITECTURE_LAYERS.map((layer) => (
              <article
                key={layer.label}
                className="flex flex-col justify-between gap-4 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--surface)] p-6"
              >
                <div className="space-y-3">
                  <div className="flex items-center justify-between">
                    <span className="font-[var(--font-mono)] text-xs font-semibold text-[var(--accent)]">
                      {layer.label}
                    </span>
                    <span className="rounded-full bg-[var(--surface-muted)] px-2.5 py-0.5 text-xs font-medium text-[var(--fg-muted)]">
                      {layer.status}
                    </span>
                  </div>
                  <h3 className="text-base font-semibold text-[var(--fg)]">
                    {layer.title}
                  </h3>
                  <p className="text-sm leading-relaxed text-[var(--fg-muted)]">
                    {layer.description}
                  </p>
                </div>
              </article>
            ))}
          </div>
        </section>
      </main>

      <footer className="border-t border-[var(--border)]">
        <div className="mx-auto flex max-w-5xl flex-col gap-2 px-6 py-6 text-xs text-[var(--fg-muted)] sm:flex-row sm:items-center sm:justify-between">
          <span>{appName} &middot; Phase 01 Foundation</span>
          <span>No mock orders or simulated catalog data</span>
        </div>
      </footer>
    </div>
  );
}
