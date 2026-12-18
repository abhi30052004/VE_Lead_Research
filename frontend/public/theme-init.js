(function () {
  try {
    var t = localStorage.getItem("ve_theme");
    var mode = t === "light" ? "light" : "dark";
    document.documentElement.classList.toggle("dark", mode === "dark");
    document.documentElement.dataset.theme = mode;
  } catch (e) {}
})();
