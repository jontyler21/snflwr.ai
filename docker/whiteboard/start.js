// The drawing program looks here for its fonts, and not on its maker's servers.
window.EXCALIDRAW_ASSET_PATH = new URL("./", document.baseURI).href;

try {
  const theme = window.localStorage.getItem("excalidraw-theme") || "light";
  const dark =
    theme === "dark" ||
    (theme === "system" &&
      window.matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.classList.toggle("dark", dark);
} catch (error) {
  // A browser that keeps no data for this page. It starts in light colors.
}

// The list of all commands also names the services that nginx.conf stops. Its button is
// hidden in whiteboard.css, and these are its keys.
window.addEventListener(
  "keydown",
  (event) => {
    const opensTheList =
      (event.ctrlKey || event.metaKey) &&
      !event.altKey &&
      (event.key === "/" ||
        (event.shiftKey && event.key.toLowerCase() === "p"));
    if (opensTheList) {
      event.preventDefault();
      event.stopImmediatePropagation();
    }
  },
  { capture: true },
);
