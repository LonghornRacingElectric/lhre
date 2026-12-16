(() => {
  const reportUrl = new URL("../../assets/telemetry/union-report.json", document.currentScript.src);
  const repo = "https://github.com/LonghornRacingElectric/lhre";
  const enrollmentPath = "apps/telemetry/schema_registry/enrollment.json";

  function element(tag, text) {
    const node = document.createElement(tag);
    node.textContent = text ?? "";
    return node;
  }

  function rows(table, values) {
    table.tBodies[0].replaceChildren(...values.map((cells) => {
      const row = element("tr");
      row.append(...cells.map((cell) => element("td", cell ?? "—")));
      return row;
    }));
  }

  function describe(list, items) {
    list.replaceChildren(...items.flatMap(([label, value]) => [
      element("dt", label), element("dd", value || "—"),
    ]));
  }

  function download(name, value) {
    const blob = new Blob([JSON.stringify(value, null, 2) + "\n"], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const link = element("a");
    link.href = url;
    link.download = name;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function installView() {
    const panel = document.getElementById("artemis-schema-union-view");
    if (!panel || panel.dataset.initialized) return;
    panel.dataset.initialized = "true";
    panel.innerHTML = `
      <p>Review the latest continuous integration (CI) report for the Artemis server and its BEVO producer.</p>
      <label>Open a CI report <input type="file" data-ui="upload" accept=".json,application/json"></label>
      <p data-ui="reportStatus" role="status">Loading the latest CI report…</p>
      <div data-ui="report" hidden>
        <dl class="schema-union-identities" data-ui="identities"></dl>
        <div class="schema-union-scroll">
          <table data-ui="branches">
            <caption>Branch results</caption>
            <thead><tr><th>Branch</th><th>Result</th><th>Revision</th><th>Schema ID or reason</th></tr></thead>
            <tbody></tbody>
          </table>
        </div>
        <details>
          <summary>Telemetry fields and provenance</summary>
          <label>Filter fields <input type="search" data-ui="fieldSearch"></label>
          <div class="schema-union-scroll">
            <table data-ui="fields">
              <thead><tr><th>Protobuf path</th><th>Field</th><th>Type</th><th>Unit</th><th>Source branches</th></tr></thead>
              <tbody></tbody>
            </table>
          </div>
        </details>
        <details data-ui="canSection" hidden>
          <summary>Branch CAN definitions</summary>
          <label>CAN branch <select data-ui="canBranch"></select></label>
          <button class="md-button" type="button" data-ui="canDownload">Download CAN JSON</button>
          <div class="schema-union-scroll">
            <table data-ui="canPackets">
              <thead><tr><th>CAN ID</th><th>Packet</th><th>Bus</th><th>DLC (bytes)</th><th>Signals</th></tr></thead>
              <tbody></tbody>
            </table>
          </div>
        </details>
      </div>
      <details data-ui="policySection">
        <summary>Draft an enrollment change</summary>
        <p>Track a branch tip, pin a commit, or hold a branch. Select one BEVO producer for the car.</p>
        <label>Selected BEVO branch <select data-ui="selectedBranch"></select></label>
        <div class="schema-union-scroll">
          <table data-ui="policy">
            <thead><tr><th>Branch</th><th>Mode</th><th>Commit SHA</th><th></th></tr></thead>
            <tbody></tbody>
          </table>
        </div>
        <form data-ui="add">
          <label>New branch <input data-ui="branchName" type="text" required></label>
          <button class="md-button" type="submit">Add branch</button>
        </form>
        <p data-ui="policyStatus" role="status"></p>
        <button class="md-button" type="button" data-ui="export">Download enrollment.json</button>
        <a class="md-button" href="${repo}/edit/main/${enrollmentPath}">Edit policy on GitHub</a>
        <a href="${repo}/compare/main...">Open a pull request</a>
        <p>Apply the draft in GitHub and open a pull request. CI checks compatibility before promotion.</p>
      </details>`;

    const get = (name) => panel.querySelector(`[data-ui="${name}"]`);
    let report;
    get("upload").addEventListener("change", async ({ target }) => {
      if (!target.files.length) return;
      try {
        showReport(JSON.parse(await target.files[0].text()), target.files[0].name);
      } catch {
        get("reportStatus").textContent = "Could not read this file. Select union-report.json from CI.";
      } finally {
        target.value = "";
      }
    });

    function showReport(value, source) {
      if (!value.schema?.schema_id || !Array.isArray(value.schema.fields)
          || !Array.isArray(value.accepted) || !Array.isArray(value.held)) {
        throw new Error("Invalid union report");
      }
      report = value;
      describe(get("identities"), [
        ["Schema ID", report.schema.schema_id],
        ["Storage ID", report.storage?.storage_id],
        ["Main revision", report.main_revision],
        ["Promoted release", report.reference],
        ["Previous promoted release", report.previous_reference],
        ["Selected BEVO branch", report.selected?.branch],
        ["Selected BEVO image", report.selected?.bevo_release],
      ]);
      rows(get("branches"), [
        ...report.accepted.map((item) => [item.branch, "Accepted", item.revision, item.schema_id]),
        ...report.held.map((item) => [item.branch, "Held", item.revision, item.reason]),
      ]);
      const definitions = Object.entries(report.can_by_branch ?? {})
        .filter(([, packets]) => Array.isArray(packets));
      get("canBranch").replaceChildren(...definitions.map(([branch]) => new Option(branch, branch)));
      if (definitions.some(([branch]) => branch === report.selected?.branch)) {
        get("canBranch").value = report.selected.branch;
      }
      get("canSection").hidden = !definitions.length;
      renderCan();
      renderFields();
      get("report").hidden = false;
      const stage = report.reference ? "promoted union" : "candidate report";
      get("reportStatus").textContent = `${source} · ${stage}`;
    }

    function renderFields() {
      const filter = get("fieldSearch").value.trim().toLowerCase();
      const values = report.schema.fields.map((field) => {
        const path = field.path.join(".");
        const sources = report.provenance?.[path]?.join(", ");
        return [path, field.names.join("."), field.type + (field.repeated ? "[]" : ""), field.unit, sources];
      }).filter((field) => field.join(" ").toLowerCase().includes(filter));
      rows(get("fields"), values);
    }

    function renderCan() {
      const packets = report.can_by_branch?.[get("canBranch").value] ?? [];
      rows(get("canPackets"), packets.map((packet) => [
        `0x${packet.packet_id.toString(16).toUpperCase().padStart(3, "0")}`,
        packet.packet_name,
        packet.bus,
        packet.data_length,
        packet.bytes.map((signal) => signal.name).join(", "),
      ]));
    }

    get("fieldSearch").addEventListener("input", renderFields);
    get("canBranch").addEventListener("change", renderCan);
    get("canDownload").addEventListener("click", () => {
      download("can.json", report.can_by_branch[get("canBranch").value]);
    });
    fetch(reportUrl)
      .then((response) => {
        if (!response.ok) throw new Error("Report unavailable");
        return response.json();
      })
      .then((value) => {
        if (!report) showReport(value, "Latest CI report");
      })
      .catch(() => {
        if (!report) get("reportStatus").textContent = "No CI report is available here. Open a report from GitHub Actions.";
      });

    const policy = JSON.parse(panel.dataset.enrollment);
    const rules = new Map(Object.entries(policy.branches));
    const selector = get("selectedBranch");
    function renderPolicy() {
      const active = ["main", ...[...rules].filter(([, rule]) => rule.mode !== "hold").map(([branch]) => branch)];
      selector.replaceChildren(...active.map((branch) => new Option(branch, branch)));
      selector.value = active.includes(policy.selected_branch) ? policy.selected_branch : "main";
      policy.selected_branch = selector.value;
      const table = get("policy");
      rows(table, [["main", "Track", "Latest successful CI required", ""], ...[...rules].map(([branch]) => [branch, "", "", ""])]);
      [...rules].forEach(([branch, rule], index) => {
        const row = table.tBodies[0].rows[index + 1];
        const mode = element("select");
        mode.setAttribute("aria-label", `Mode for ${branch}`);
        mode.append(new Option("Track", "track"), new Option("Hold", "hold"), new Option("Pin", "pin"));
        mode.value = rule.mode;
        mode.addEventListener("change", () => {
          rule.mode = mode.value;
          renderPolicy();
          table.tBodies[0].rows[index + 1].cells[1].firstChild.focus();
        });
        row.cells[1].append(mode);
        if (rule.mode === "pin") {
          const revision = element("input");
          revision.value = rule.revision ?? "";
          revision.setAttribute("aria-label", `Commit SHA for ${branch}`);
          revision.addEventListener("input", () => { rule.revision = revision.value.trim(); });
          row.cells[2].append(revision);
        }
        const remove = element("button", "Remove");
        remove.type = "button";
        remove.className = "md-button";
        remove.setAttribute("aria-label", `Remove ${branch}`);
        remove.addEventListener("click", () => {
          rules.delete(branch);
          renderPolicy();
          get("branchName").focus();
        });
        row.cells[3].append(remove);
      });
    }

    selector.addEventListener("change", () => { policy.selected_branch = selector.value; });
    get("add").addEventListener("submit", (event) => {
      event.preventDefault();
      const input = get("branchName");
      const branch = input.value.trim();
      if (!/^[a-zA-Z0-9][a-zA-Z0-9_.\/-]*$/.test(branch)
          || branch.includes("..") || branch === "main" || rules.has(branch)) {
        get("policyStatus").textContent = "Enter a valid branch name that is not in the policy.";
        return;
      }
      rules.set(branch, { mode: "track" });
      input.value = "";
      get("policyStatus").textContent = "";
      renderPolicy();
    });
    get("export").addEventListener("click", () => {
      for (const [branch, rule] of rules) {
        if (rule.mode === "pin" && !/^[a-f0-9]{40}$/.test(rule.revision ?? "")) {
          get("policyStatus").textContent = `Enter the full commit SHA for ${branch}.`;
          return;
        }
      }
      const branches = Object.fromEntries([...rules].sort(([a], [b]) => a.localeCompare(b)).map(([branch, rule]) => [
        branch, rule.mode === "pin" ? { mode: "pin", revision: rule.revision } : { mode: rule.mode },
      ]));
      download("enrollment.json", { format_version: 1, selected_branch: policy.selected_branch, branches });
      get("policyStatus").textContent = "Enrollment draft downloaded.";
    });
    renderPolicy();
  }

  if (typeof document$ !== "undefined") {
    document$.subscribe(installView);
  } else if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", installView);
  } else {
    installView();
  }
})();
