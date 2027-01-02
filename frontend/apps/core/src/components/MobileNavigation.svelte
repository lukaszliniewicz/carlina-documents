<script lang="ts">
  import type { FrontendNavigationItem } from "@carlina/sdk";
  import { Icon } from "@carlina/ui";

  import { isCurrentDestination } from "../lib/application-profile.ts";
  import { navigationIcon } from "../lib/navigation-icon.ts";

  interface Props {
    navigation: FrontendNavigationItem[];
    currentPath: string;
    /** The open menu covers the page; nothing behind it takes the focus. */
    inert?: boolean;
    onnavigate: (item: FrontendNavigationItem, event: MouseEvent) => void;
  }

  let { navigation, currentPath, inert = false, onnavigate }: Props = $props();
  // The main destinations, then others while there is room. The menu has them all.
  const items = $derived(
    [
      ...navigation.filter((item) => item.section === "primary"),
      ...navigation.filter((item) => item.section !== "primary"),
    ].slice(0, 4),
  );

  function isActive(item: FrontendNavigationItem): boolean {
    return isCurrentDestination(item.href, currentPath);
  }
</script>

<nav aria-label="Main destinations" {inert}>
  {#each items as item (item.id)}
    <a
      href={item.href}
      class:active={isActive(item)}
      aria-current={isActive(item) ? "page" : undefined}
      onclick={(event) => onnavigate(item, event)}
    >
      <Icon name={navigationIcon(item.icon)} size={17} />
      <span>{item.label}</span>
    </a>
  {/each}
</nav>

<style>
  nav {
    position: fixed;
    z-index: 35;
    inset: auto 0 0;
    height: var(--shell-bottom-height);
    display: none;
    grid-auto-flow: column;
    grid-auto-columns: minmax(0, 1fr);
    border-top: 1px solid var(--color-rule-strong);
    background: var(--color-surface);
  }

  a {
    min-width: 0;
    display: grid;
    place-content: center;
    justify-items: center;
    gap: 0.24rem;
    border-right: 1px solid var(--color-rule);
    color: var(--color-ink-muted);
    font-size: 0.75rem;
    font-weight: 600;
    text-decoration: none;
  }

  a:last-child {
    border-right: 0;
  }

  a.active {
    background: var(--color-clay-muted);
    color: var(--color-ink);
    box-shadow: inset 0 3px 0 var(--color-clay);
  }

  a span {
    max-width: 100%;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  @media (max-width: 64rem) {
    nav {
      display: grid;
    }
  }
</style>
