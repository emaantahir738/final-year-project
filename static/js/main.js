for (const link of document.querySelectorAll("nav a")) {
  if (link.pathname === window.location.pathname) {
    link.setAttribute("aria-current", "page");
  }
}
