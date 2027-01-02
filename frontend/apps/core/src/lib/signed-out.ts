export const SIGNED_OUT_EVENT = "carlina:signed-out";

/**
 * Announce that the session has ended as soon as the server says so.
 *
 * Applications have request code of their own. Here all of their answers pass, so
 * that none of them has to look for this one.
 */
export function watchForSignOut(target: Window = window): void {
  const request = target.fetch.bind(target);
  target.fetch = async (...options) => {
    const response = await request(...options);
    if (response.status === 401 && response.headers.get("X-Carlina-Session") === "ended") {
      target.dispatchEvent(new CustomEvent(SIGNED_OUT_EVENT));
    }
    return response;
  };
}

/** The address of the sign-in page that leads back to where a person is now. */
export function signInAddress(location: Location = window.location): string {
  return `/login?next=${encodeURIComponent(location.pathname + location.search + location.hash)}`;
}
