(function () {
  "use strict";

  var RESET_TIMEOUT_MS = 8000;

  function iniciarApp() {
    var menuToggle = document.querySelector("[data-menu-toggle]");
    var sidebar = null;

    if (menuToggle) {
      var controlsId = menuToggle.getAttribute("aria-controls");
      if (controlsId) {
        sidebar = document.getElementById(controlsId);
      }
    }

    function cerrarSidebar(devolverFoco) {
      if (!sidebar || !sidebar.classList.contains("is-open")) {
        return;
      }
      sidebar.classList.remove("is-open");
      if (menuToggle) {
        menuToggle.setAttribute("aria-expanded", "false");
        if (devolverFoco) {
          menuToggle.focus();
        }
      }
    }

    if (menuToggle && sidebar) {
      menuToggle.addEventListener("click", function () {
        var abrir = !sidebar.classList.contains("is-open");
        sidebar.classList.toggle("is-open", abrir);
        menuToggle.setAttribute("aria-expanded", abrir ? "true" : "false");
        if (abrir) {
          var primerEnlace = sidebar.querySelector("a, button");
          if (primerEnlace) {
            primerEnlace.focus();
          }
        }
      });

      document.addEventListener("click", function (event) {
        if (!sidebar.classList.contains("is-open")) {
          return;
        }
        var target = event.target;
        if (
          target instanceof Node &&
          !sidebar.contains(target) &&
          !menuToggle.contains(target)
        ) {
          cerrarSidebar(false);
        }
      });

      sidebar.addEventListener("click", function (event) {
        var target = event.target;
        if (target instanceof Element && target.closest("a.nav-link")) {
          cerrarSidebar(false);
        }
      });
    }

    // Toggles accesibles opcionales para secciones (sin ocultar si falla JS)
    var toggles = document.querySelectorAll("[data-toggle-target]");
    toggles.forEach(function (trigger) {
      var targetId = trigger.getAttribute("data-toggle-target");
      if (!targetId) {
        return;
      }
      var panel = document.getElementById(targetId);
      if (!panel) {
        return;
      }
      trigger.addEventListener("click", function () {
        var expandir = panel.hasAttribute("hidden");
        if (expandir) {
          panel.removeAttribute("hidden");
          trigger.setAttribute("aria-expanded", "true");
        } else {
          panel.setAttribute("hidden", "");
          trigger.setAttribute("aria-expanded", "false");
        }
      });
    });

    // Tecla Escape: cierra sidebar móvil, toggles abiertos y <details data-esc-close>
    document.addEventListener("keydown", function (event) {
      if (event.key !== "Escape") {
        return;
      }

      if (sidebar && sidebar.classList.contains("is-open")) {
        cerrarSidebar(true);
        return;
      }

      var openDetails = document.querySelectorAll("details[data-esc-close][open]");
      if (openDetails.length > 0) {
        var ultimo = openDetails[openDetails.length - 1];
        ultimo.removeAttribute("open");
        var summary = ultimo.querySelector("summary");
        if (summary) {
          summary.focus();
        }
        return;
      }

      toggles.forEach(function (trigger) {
        var targetId = trigger.getAttribute("data-toggle-target");
        if (!targetId) {
          return;
        }
        var panel = document.getElementById(targetId);
        if (panel && !panel.hasAttribute("hidden")) {
          panel.setAttribute("hidden", "");
          trigger.setAttribute("aria-expanded", "false");
          if (panel.contains(document.activeElement)) {
            trigger.focus();
          }
        }
      });
    });

    // Feedback visual anti-doble-clic sin bloquear el envío ni la validación del servidor
    var formularios = document.querySelectorAll('form[method="post"], form[method="POST"]');
    var temporizadores = [];

    function restaurarFormulario(form) {
      form.classList.remove("is-submitting");
      form.removeAttribute("aria-busy");
      delete form.dataset.submitting;
      var botones = form.querySelectorAll('button[type="submit"], input[type="submit"]');
      botones.forEach(function (btn) {
        btn.disabled = false;
        btn.removeAttribute("aria-busy");
        if (btn.dataset.originalLabel) {
          if (btn instanceof HTMLInputElement) {
            btn.value = btn.dataset.originalLabel;
          } else {
            btn.textContent = btn.dataset.originalLabel;
          }
        }
      });
    }

    formularios.forEach(function (form) {
      if (form.hasAttribute("data-no-loading")) {
        return;
      }
      form.addEventListener("submit", function (event) {
        if (typeof form.checkValidity === "function" && !form.checkValidity()) {
          return;
        }
        if (form.dataset.submitting === "true") {
          return;
        }

        form.dataset.submitting = "true";
        form.classList.add("is-submitting");
        form.setAttribute("aria-busy", "true");

        var submitter =
          event.submitter instanceof HTMLElement
            ? event.submitter
            : form.querySelector('button[type="submit"], input[type="submit"]');

        if (submitter instanceof HTMLButtonElement || submitter instanceof HTMLInputElement) {
          var loadingText = submitter.getAttribute("data-loading-text");
          if (loadingText) {
            submitter.dataset.originalLabel =
              submitter instanceof HTMLInputElement
                ? submitter.value
                : submitter.textContent || "";
            if (submitter instanceof HTMLInputElement) {
              submitter.value = loadingText;
            } else {
              submitter.textContent = loadingText;
            }
          }
          submitter.setAttribute("aria-busy", "true");
          // Se difiere disabled al siguiente turno para conservar name/value del submitter en el POST
          window.setTimeout(function () {
            if (form.dataset.submitting === "true") {
              submitter.disabled = true;
            }
          }, 0);
        }

        var timerId = window.setTimeout(function () {
          restaurarFormulario(form);
        }, RESET_TIMEOUT_MS);
        temporizadores.push(timerId);
      });
    });

    window.addEventListener("pageshow", function () {
      temporizadores.forEach(function (id) {
        window.clearTimeout(id);
      });
      temporizadores = [];
      formularios.forEach(restaurarFormulario);
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", iniciarApp);
  } else {
    iniciarApp();
  }
})();
(function () {
  function actualizarActivoSolicitudes() {
    if (window.location.pathname !== "/solicitudes") return;

    var linkPropias = document.querySelector('.sidebar .nav-link[href="/solicitudes"]');
    var linkEquipo = document.querySelector('.sidebar .nav-link[href="/solicitudes#cola-equipo"]');
    if (!linkPropias || !linkEquipo) return;

    if (window.location.hash === "#cola-equipo") {
      linkPropias.removeAttribute("aria-current");
      linkEquipo.setAttribute("aria-current", "page");
    } else {
      linkEquipo.removeAttribute("aria-current");
      linkPropias.setAttribute("aria-current", "page");
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", actualizarActivoSolicitudes);
  } else {
    actualizarActivoSolicitudes();
  }
  window.addEventListener("hashchange", actualizarActivoSolicitudes);
  window.addEventListener("pageshow", actualizarActivoSolicitudes);
})();