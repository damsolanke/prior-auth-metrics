// Upload form for /admin. Static Web Apps only serves this page to the admin
// role; the API checks the role again on every upload.
(function () {
  "use strict";

  var MAX_BYTES = 10 * 1024 * 1024;
  var LAYOUTS = {
    requests: ["request_id", "item_code", "item_name", "category", "request_type", "submitted_at", "decided_at",
      "initial_decision", "extended", "appealed", "appeal_outcome", "member_id"],
    items: ["item_code", "code_system", "item_name", "category", "effective_from", "effective_to"]
  };

  var form = document.getElementById("upload-form");
  var input = document.getElementById("csv-file");
  var button = document.getElementById("upload-button");
  var result = document.getElementById("upload-result");

  function show(message, details, isError) {
    result.textContent = "";
    result.className = "result" + (isError ? " result--error" : "");
    result.appendChild(document.createElement("p")).textContent = message;
    if (details && details.length) {
      var list = document.createElement("ul");
      details.forEach(function (line) {
        list.appendChild(document.createElement("li")).textContent = line;
      });
      result.appendChild(list);
    }
  }

  function layoutOf(headerLine) {
    var names = headerLine.replace(/^\uFEFF/, "").split(",").map(function (name) {
      return name.trim().toLowerCase();
    }).sort();
    return Object.keys(LAYOUTS).find(function (kind) {
      return LAYOUTS[kind].slice().sort().join(",") === names.join(",");
    });
  }

  function loadUser() {
    fetch("/.auth/me", { cache: "no-store" })
      .then(function (response) { return response.json(); })
      .then(function (payload) {
        var principal = payload && payload.clientPrincipal;
        document.getElementById("signed-in-user").textContent = principal ? principal.userDetails : "nobody";
      })
      .catch(function () {
        document.getElementById("signed-in-user").textContent = "unknown";
      });
  }

  form.addEventListener("submit", function (event) {
    event.preventDefault();
    var file = input.files && input.files[0];
    if (!file) {
      show("Choose a CSV file first.", null, true);
      return;
    }
    if (!/\.csv$/i.test(file.name)) {
      show("Only .csv files are accepted.", null, true);
      return;
    }
    if (file.size > MAX_BYTES) {
      show("The file is larger than 10 MB.", null, true);
      return;
    }

    file.slice(0, 4096).text().then(function (head) {
      var kind = layoutOf(head.split(/\r?\n/)[0] || "");
      if (!kind) {
        show("The header row does not match the requests layout or the list layout.", null, true);
        return;
      }
      button.disabled = true;
      show("Uploading " + file.name + " (" + kind + ").", null, false);
      return fetch("/api/upload", {
        method: "POST",
        headers: { "Content-Type": "text/csv", "X-Upload-Filename": file.name },
        body: file,
        redirect: "manual",
        credentials: "same-origin"
      }).then(function (response) {
        if (response.type === "opaqueredirect" || response.status === 401) {
          show("Your sign-in has expired. Reload the page to sign in again.", null, true);
          return;
        }
        return response.json().then(function (body) {
          if (response.status === 201) {
            show("Saved as " + body.stored_as + ". " + body.rows + " " + body.kind + " rows. " + body.next_step,
              null, false);
            form.reset();
          } else {
            show(body.error || "The upload failed.", body.details, true);
          }
        });
      });
    }).catch(function () {
      show("The upload did not reach the server. Check your connection and try again.", null, true);
    }).then(function () {
      button.disabled = false;
    });
  });

  loadUser();
})();
