<script lang="ts">
  import { shouldUseClientNavigation } from "@carlina/sdk";
  import { Icon } from "@carlina/ui";
  import type { SettingsSection } from "../../lib/model-settings.ts";
  import { settingsSections } from "../../lib/settings-sections.ts";

  interface Props {
    active: SettingsSection;
    isAdmin: boolean;
    documents?: boolean;
    navigate: (
      href: string,
      clientRoute?: boolean,
      options?: { replace?: boolean },
    ) => "client" | "document";
  }

  let { active, isAdmin, documents = false, navigate }: Props = $props();
  let links = $state<HTMLDivElement>();
  const sections = $derived(settingsSections(isAdmin, documents));

  function revealActiveLink(): void {
    links
      ?.querySelector<HTMLAnchorElement>('a[aria-current="page"]')
      ?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }

  function scrollLinks(event: KeyboardEvent): void {
    if (!links || !["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) {
      return;
    }
    event.preventDefault();
    if (event.key === "Home" || event.key === "End") {
      links.scrollTo({ left: event.key === "Home" ? 0 : links.scrollWidth, behavior: "smooth" });
      return;
    }
    links.scrollBy({
      left: event.key === "ArrowLeft" ? -links.clientWidth * 0.7 : links.clientWidth * 0.7,
      behavior: "smooth",
    });
  }

  $effect(() => {
    active;
    if (typeof window === "undefined") return;
    const frame = window.requestAnimationFrame(revealActiveLink);
    return () => window.cancelAnimationFrame(frame);
  });

  function activate(href: string, event: MouseEvent): void {
    if (!shouldUseClientNavigation(event)) return;
    event.preventDefault();
    navigate(href, true);
  }
</script>

<nav aria-label="Settings sections">
  <span class="settings-nav__heading">Settings</span>
  <div
    class="settings-nav__links"
    role="group"
    bind:this={links}
  >
    {#each sections as section (section.id)}
      <a
        href={section.href}
        class:active={active === section.id}
        aria-current={active === section.id ? "page" : undefined}
        onclick={(event) => activate(section.href, event)}
        onkeydown={scrollLinks}
      >
        {section.label}
        {#if section.id === "administration"}
          <Icon name="shield" size={14} />
        {/if}
      </a>
    {/each}
  </div>
</nav>

<style>
  nav {
    width: min(100%, 100rem);
    min-width: 0;
    min-height: 4.3rem;
    display: flex;
    align-items: stretch;
    justify-content: space-between;
    gap: 1.5rem;
    border-bottom: 1px solid var(--color-rule-strong);
    margin: 0 auto;
    padding-inline: clamp(1.4rem, 4vw, 3.5rem);
    background: var(--color-paper);
  }

  .settings-nav__heading {
    align-self: center;
    color: var(--color-ink-muted);
    font-size: 0.75rem;
    font-weight: 600;
  }

  .settings-nav__links {
    min-width: 0;
    display: flex;
    align-items: stretch;
    overflow-x: auto;
    overscroll-behavior-inline: contain;
    scrollbar-width: none;
  }

  .settings-nav__links::-webkit-scrollbar {
    display: none;
  }

  a {
    flex: 0 0 auto;
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 0.42rem;
    border-inline-start: 1px solid var(--color-rule);
    padding: 0.8rem 1rem;
    color: var(--color-ink-muted);
    font-size: 0.72rem;
    font-weight: 680;
    text-decoration: none;
    white-space: nowrap;
  }

  a:last-child {
    border-inline-end: 1px solid var(--color-rule);
  }

  a:hover {
    background: var(--color-surface);
    color: var(--color-ink);
  }

  a.active {
    box-shadow: inset 0 -3px 0 var(--color-clay);
    background: var(--color-surface);
    color: var(--color-ink);
  }

  a:focus-visible {
    outline: 2px solid var(--color-focus);
    outline-offset: -2px;
  }

  @media (max-width: 68rem) {
    nav {
      display: block;
      padding-inline: 0;
    }

    .settings-nav__heading {
      display: block;
      padding: 1rem 1rem 0.7rem;
    }

    .settings-nav__links {
      max-width: 100%;
      border-top: 1px solid var(--color-rule);
      touch-action: pan-x;
    }
  }

  @media (max-width: 34rem) {
    a {
      padding: 0.7rem;
    }
  }
</style>
