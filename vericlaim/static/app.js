const $ = (id) => document.getElementById(id);
const labels = new Intl.NumberFormat("fr-FR", { maximumFractionDigits: 2 });
const euros = new Intl.NumberFormat("fr-FR", { style: "currency", currency: "EUR", maximumFractionDigits: 2 });
const decisionTitles = { covered: "Sinistre couvert", not_covered: "Sinistre non couvert", undetermined: "Dossier à examiner" };
const routes = { automatic: "Décision automatique", human_review: "Revue humaine", fraud_review: "Revue fraude" };
const risks = { low: "Faible", high: "Élevé", unknown: "Indéterminé" };
const caseNames = {
  "CLM-SYN-001": "Collision en stationnement",
  "CLM-SYN-002": "Choc frontal",
  "CLM-SYN-003": "Collision déclarée de nuit",
  "CLM-SYN-004": "Panne moteur",
};
const evidenceNames = {
  "ev-form-incident": ["Formulaire", "Déclaration du sinistre"],
  "ev-document-estimate": ["Devis", "Estimation des réparations"],
  "ev-policy-coverage": ["Police", "Garanties et franchise"],
  "ev-dossier-issues": ["Contrôle", "Pièces à vérifier"],
};

let mode = "examples";
let selected = "";
let busy = false;

function element(tag, text, className) {
  const node = document.createElement(tag);
  node.textContent = text;
  if (className) node.className = className;
  return node;
}

function showNotice(message, error = false) {
  $("notice").textContent = message;
  $("notice").dataset.error = String(error);
}

function updateControls() {
  $("analyze").disabled = busy || (mode === "examples" ? !selected : !$("form-file").files.length);
  document.querySelector(".result").setAttribute("aria-busy", String(busy));
  document.querySelectorAll(".mode button, .cases button, #upload input").forEach((input) => {
    input.disabled = busy;
  });
}

function resetResult() {
  $("record").hidden = true;
  showNotice(mode === "examples" ? "Lance l’analyse du dossier sélectionné." : "Choisis un formulaire à analyser.");
}

function switchMode(next) {
  mode = next;
  $("cases").hidden = next !== "examples";
  $("upload").hidden = next !== "import";
  $("examples-mode").setAttribute("aria-pressed", String(next === "examples"));
  $("import-mode").setAttribute("aria-pressed", String(next === "import"));
  resetResult();
  updateControls();
}

function selectCase(id) {
  selected = id;
  $("cases").querySelectorAll("button").forEach((button) => {
    button.setAttribute("aria-pressed", String(button.dataset.case === selected));
  });
  resetResult();
  updateControls();
}

function evidenceRow(entry) {
  const details = document.createElement("details");
  details.className = "evidence";
  const summary = document.createElement("summary");
  const [heading, rest] = entry.claim.split(/\n(.+)/s, 2);
  const [category, title] = evidenceNames[entry.evidence_id] || [entry.attributes.clause_id || "Preuve", heading];
  summary.append(element("span", category, "evidence-type"), element("span", title, "evidence-caption"));
  const body = element("div", "", "evidence-body");
  body.append(element("p", entry.attributes.clause_id ? rest || heading : entry.claim));
  if (entry.evidence_id === "ev-form-incident") {
    const { date, declared_amount: amount } = entry.attributes;
    body.append(element("p", amount == null ? date : date + " · " + euros.format(Number(amount))));
  }
  body.append(element("small", entry.source_ref + " · " + entry.evidence_id));
  details.append(summary, body);
  return details;
}

function render(data) {
  const { decision, evidence, elapsed_ms: elapsed, fraud_threshold: threshold } = data;
  $("result-id").textContent = decision.claim_id;
  $("decision-title").textContent = decisionTitles[decision.decision];
  $("route").textContent = routes[decision.route];
  $("route").dataset.route = decision.route;
  $("explanation").textContent = decision.explanation;
  $("amount").textContent = decision.eligible_amount_eur == null ? "—" : euros.format(decision.eligible_amount_eur);
  $("elapsed").textContent = labels.format(elapsed) + " ms";
  $("risk").textContent = risks[decision.fraud_risk];
  $("score").textContent = decision.fraud_risk === "unknown" ? "" : labels.format(decision.fraud_score) + " / 1";
  const scale = $("risk-scale");
  scale.hidden = decision.fraud_risk === "unknown";
  scale.dataset.risk = decision.fraud_risk;
  scale.setAttribute("aria-valuenow", String(decision.fraud_score));
  scale.title = "Seuil de revue fraude : " + labels.format(threshold);
  scale.querySelector(".threshold").style.left = (threshold * 100) + "%";
  $("risk-fill").style.width = (decision.fraud_score * 100) + "%";

  const issues = [...new Set([...decision.fraud_signals, ...evidence.consistency.issues])];
  $("issue-list").replaceChildren(...issues.map((issue) => element("li", issue)));
  $("issues").hidden = issues.length === 0;
  const byId = new Map(evidence.evidences.map((entry) => [entry.evidence_id, entry]));
  const cited = decision.citations.map((id) => byId.get(id)).filter(Boolean);
  $("evidence-count").textContent = cited.length + (cited.length === 1 ? " preuve citée" : " preuves citées");
  $("evidence-list").replaceChildren(...cited.map(evidenceRow));
  $("record").hidden = false;
  showNotice("");
}

async function analyze() {
  busy = true;
  updateControls();
  $("record").hidden = true;
  showNotice("Analyse du dossier en cours…");
  try {
    let payload;
    if (mode === "examples") {
      payload = { case_id: selected };
    } else {
      const form = $("form-file").files[0];
      const estimate = $("estimate-file").files[0];
      if (form.size + (estimate?.size || 0) > 450_000) throw new Error("Choisis des fichiers de démonstration de moins de 450 Ko au total.");
      let claim;
      try {
        claim = JSON.parse(await form.text());
      } catch {
        throw new Error("Le formulaire sélectionné ne contient pas de JSON valide.");
      }
      payload = { form: claim, estimate: estimate ? await estimate.text() : null };
    }
    const response = await fetch("/api/analyze", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await response.json();
    if (!response.ok || data.error) throw new Error(data.error || "L’analyse a échoué.");
    render(data);
  } catch (error) {
    showNotice(error.message, true);
  } finally {
    busy = false;
    updateControls();
  }
}

async function init() {
  try {
    const response = await fetch("/api/cases");
    if (!response.ok) throw new Error("Impossible de charger les dossiers.");
    const { cases } = await response.json();
    if (!cases.length) throw new Error("Aucun dossier disponible.");
    cases.forEach((id) => {
      const button = element("button", "", "case-button");
      const caption = element("span", "");
      caption.append(element("strong", id), element("small", caseNames[id] || "Dossier synthétique"));
      button.type = "button";
      button.dataset.case = id;
      const arrow = element("span", "›");
      arrow.setAttribute("aria-hidden", "true");
      button.append(caption, arrow);
      button.addEventListener("click", () => selectCase(id));
      $("cases").append(button);
    });
    selectCase(cases[0]);
    await analyze();
  } catch (error) {
    showNotice(error.message, true);
    updateControls();
  }
}

$("examples-mode").addEventListener("click", () => switchMode("examples"));
$("import-mode").addEventListener("click", () => switchMode("import"));
$("form-file").addEventListener("change", () => { resetResult(); updateControls(); });
$("estimate-file").addEventListener("change", () => { resetResult(); updateControls(); });
$("analyze").addEventListener("click", analyze);
init();
