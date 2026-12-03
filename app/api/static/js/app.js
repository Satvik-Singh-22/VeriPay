// VeriPay reviewer interface — progressive enhancement only.
// The upload form, correction form and resolution form all work without this file.
(function () {
  "use strict";

  // ------------------------------------------------------------- drop zone
  var form = document.getElementById("upload-form");
  var zone = document.getElementById("dropzone");
  var input = document.getElementById("upload-input");
  var fileLabel = document.getElementById("dropzone-file");
  var status = document.getElementById("dropzone-status");
  var submit = document.getElementById("upload-submit");

  function setStatus(message, state) {
    if (!status) return;
    status.textContent = message || "";
    status.dataset.state = state || "idle";
  }

  function looksLikePdf(file) {
    if (!file) return false;
    var name = (file.name || "").toLowerCase();
    return file.type === "application/pdf" || name.slice(-4) === ".pdf";
  }

  function showFile(file) {
    if (!fileLabel) return;
    fileLabel.textContent = file ? file.name : "";
    fileLabel.title = file ? file.name : "";
  }

  function busy(isBusy) {
    if (!zone) return;
    zone.classList.toggle("is-busy", isBusy);
    if (submit) submit.disabled = isBusy;
    if (isBusy) {
      setStatus("Reading, checking and deciding…", "busy");
    }
  }

  function acceptFile(file) {
    if (!file) {
      setStatus("Choose a PDF invoice first.", "error");
      return;
    }
    if (!looksLikePdf(file)) {
      showFile(null);
      setStatus("That is not a PDF. Only PDF invoices can be checked.", "error");
      return;
    }
    if (file.size === 0) {
      showFile(file);
      setStatus("That file is empty.", "error");
      return;
    }
    showFile(file);
    setStatus("Uploading " + file.name + "…", "busy");
    busy(true);
    form.submit();
  }

  if (input) {
    input.addEventListener("change", function () {
      var file = input.files && input.files[0];
      if (file) showFile(file);
      setStatus("", "idle");
    });
  }

  if (form) {
    form.addEventListener("submit", function (event) {
      var file = input && input.files && input.files[0];
      if (!file) {
        event.preventDefault();
        setStatus("Choose or drop a PDF invoice first.", "error");
        return;
      }
      if (!looksLikePdf(file)) {
        event.preventDefault();
        setStatus("That is not a PDF. Only PDF invoices can be checked.", "error");
        return;
      }
      busy(true);
    });
  }

  if (zone && form && input) {
    ["dragenter", "dragover"].forEach(function (name) {
      zone.addEventListener(name, function (event) {
        event.preventDefault();
        event.stopPropagation();
        zone.classList.add("is-dragover");
      });
    });
    ["dragleave", "dragend"].forEach(function (name) {
      zone.addEventListener(name, function (event) {
        event.preventDefault();
        event.stopPropagation();
        zone.classList.remove("is-dragover");
      });
    });
    zone.addEventListener("drop", function (event) {
      event.preventDefault();
      event.stopPropagation();
      zone.classList.remove("is-dragover");
      var files = event.dataTransfer && event.dataTransfer.files;
      if (!files || !files.length) return;
      if (files.length > 1) {
        setStatus("One invoice at a time — using the first PDF.", "error");
      }
      var file = files[0];
      if (!looksLikePdf(file)) {
        showFile(null);
        setStatus("That is not a PDF. Only PDF invoices can be checked.", "error");
        return;
      }
      var transfer = new DataTransfer();
      transfer.items.add(file);
      input.files = transfer.files;
      acceptFile(file);
    });
  }

  // ------------------------------------------------------- clickable ledger rows
  document.querySelectorAll("tr[data-href]").forEach(function (row) {
    row.addEventListener("click", function (event) {
      if (event.target.closest("a, button, input, select, label")) return;
      var selection = window.getSelection();
      if (selection && String(selection).length) return;
      window.location.href = row.dataset.href;
    });
  });

  // ------------------------------------------------------------------- dialogs
  function openDialog(dialog) {
    if (!dialog) return;
    if (typeof dialog.showModal === "function") {
      dialog.showModal();
    } else {
      dialog.setAttribute("open", "");
    }
  }

  function closeDialog(dialog) {
    if (!dialog) return;
    if (typeof dialog.close === "function") {
      dialog.close();
    } else {
      dialog.removeAttribute("open");
    }
  }

  document.querySelectorAll("[data-close-dialog]").forEach(function (button) {
    button.addEventListener("click", function () {
      closeDialog(button.closest("dialog"));
    });
  });

  document.querySelectorAll("dialog").forEach(function (dialog) {
    dialog.addEventListener("click", function (event) {
      if (event.target === dialog) closeDialog(dialog);
    });
  });

  var correctDialog = document.getElementById("correct-dialog");
  var correctForm = document.getElementById("correct-form");
  var correctLabel = document.getElementById("correct-label");
  var correctValue = document.getElementById("correct-value");
  var correctNote = document.getElementById("correct-note");
  var correctChanges = document.getElementById("correct-changes");
  var correctPath = null;

  document.querySelectorAll(".js-correct").forEach(function (button) {
    button.addEventListener("click", function () {
      correctPath = button.dataset.path;
      var label = button.dataset.label || correctPath;
      if (correctLabel) correctLabel.textContent = label;
      if (correctNote) {
        correctNote.textContent =
          "Changing " + label.toLowerCase() + " creates a new extraction version and re-runs the checks.";
      }
      if (correctValue) {
        correctValue.value = button.dataset.value || "";
        correctValue.focus();
        correctValue.select();
      }
      openDialog(correctDialog);
    });
  });

  if (correctForm) {
    correctForm.addEventListener("submit", function () {
      if (!correctPath || !correctChanges) return;
      var changes = {};
      changes[correctPath] = correctValue ? correctValue.value : "";
      correctChanges.value = JSON.stringify(changes);
    });
  }

  var poDialog = document.getElementById("po-dialog");
  var poNumber = document.getElementById("po-number");
  var poInput = document.getElementById("po-number-input");
  var poReason = document.getElementById("po-reason");

  document.querySelectorAll(".js-select-po").forEach(function (button) {
    button.addEventListener("click", function () {
      var po = button.dataset.po || "";
      if (poNumber) poNumber.textContent = po;
      if (poInput) poInput.value = po;
      if (poReason) {
        poReason.value = "";
        poReason.focus();
      }
      openDialog(poDialog);
    });
  });
})();
