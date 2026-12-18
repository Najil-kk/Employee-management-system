(function () {
  "use strict";

  // Animate department progress bars (widths come from data-width attributes)
  document.querySelectorAll(".js-bar").forEach(function (bar) {
    window.requestAnimationFrame(function () { bar.style.width = bar.dataset.width + "%"; });
  });

  // Mobile sidebar toggle
  var toggle = document.getElementById("sidebarToggle");
  var sidebar = document.getElementById("sidebar");
  if (toggle && sidebar) {
    toggle.addEventListener("click", function () { sidebar.classList.toggle("open"); });
    document.addEventListener("click", function (event) {
      if (sidebar.classList.contains("open") && !sidebar.contains(event.target) && !toggle.contains(event.target)) {
        sidebar.classList.remove("open");
      }
    });
  }

  // Bootstrap client-side form validation (server validates again)
  document.querySelectorAll(".needs-validation").forEach(function (form) {
    form.addEventListener("submit", function (event) {
      if (!form.checkValidity()) { event.preventDefault(); event.stopPropagation(); }
      form.classList.add("was-validated");
    });
  });

  // Show / hide password
  document.querySelectorAll(".js-toggle-password").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var input = document.getElementById(btn.dataset.target);
      var show = input.type === "password";
      input.type = show ? "text" : "password";
      btn.querySelector("i").className = show ? "bi bi-eye-slash" : "bi bi-eye";
    });
  });

  // Delete confirmation modal: point the form at the right employee
  var deleteModal = document.getElementById("deleteModal");
  if (deleteModal) {
    deleteModal.addEventListener("show.bs.modal", function (event) {
      var trigger = event.relatedTarget;
      document.getElementById("deleteName").textContent = trigger.dataset.name;
      document.getElementById("deleteForm").action = trigger.dataset.action;
    });
  }

  // Auto-dismiss success / info alerts
  document.querySelectorAll(".js-autodismiss.alert-success, .js-autodismiss.alert-info").forEach(function (alertEl) {
    setTimeout(function () {
      if (window.bootstrap) { window.bootstrap.Alert.getOrCreateInstance(alertEl).close(); }
    }, 5000);
  });
})();
