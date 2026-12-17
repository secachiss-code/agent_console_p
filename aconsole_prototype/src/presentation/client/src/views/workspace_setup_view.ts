export interface SetupField {
  readonly label: string;
  readonly placeholder?: string;
}

export interface SetupFormOptions {
  readonly title: string;
  readonly instruction: string;
  readonly fields: readonly SetupField[];
  readonly button: string;
  readonly submit: (values: readonly string[]) => Promise<void>;
}

export function showSetupForm(host: HTMLElement, options: SetupFormOptions): void {
  const doc = host.ownerDocument;
  const form = doc.createElement("form");
  form.className = "workspace-setup";

  const title = doc.createElement("h1");
  title.textContent = options.title;
  const message = doc.createElement("p");
  message.textContent = options.instruction;
  form.append(title, message);

  const inputs = options.fields.map((field) => {
    const label = doc.createElement("label");
    label.textContent = field.label;
    const input = doc.createElement("input");
    input.required = true;
    input.spellcheck = false;
    if (field.placeholder !== undefined) input.placeholder = field.placeholder;
    label.append(input);
    form.append(label);
    return input;
  });
  const button = doc.createElement("button");
  button.type = "submit";
  button.textContent = options.button;
  const error = doc.createElement("div");
  error.setAttribute("role", "alert");
  form.append(button, error);
  form.addEventListener("input", () => { error.textContent = ""; });

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (button.disabled) return;
    button.disabled = true;
    error.textContent = "";
    void options.submit(inputs.map((input) => input.value)).catch((cause: unknown) => {
      error.textContent = errorMessage(cause);
      button.disabled = false;
    });
  });

  mountSetup(host, form);
}


export interface DetectedAgent {
  readonly name: string;
  readonly executable: string;
}

export function showAgentChoices(
  host: HTMLElement,
  agents: readonly DetectedAgent[],
  registered: ReadonlySet<string>,
  select: (agent: DetectedAgent) => Promise<void>,
  custom: () => void,
): void {
  const doc = host.ownerDocument;
  const section = doc.createElement("section");
  section.className = "workspace-setup";
  const title = doc.createElement("h1");
  title.textContent = "Выберите агента";
  const status = doc.createElement("p");
  status.textContent = agents.length === 0
    ? "Известные агенты командной строки на этом компьютере не найдены."
    : "Агенты командной строки, найденные на этом компьютере.";
  const error = doc.createElement("div");
  error.setAttribute("role", "alert");
  section.append(title, status);

  const buttons = agents.map((agent) => {
    const button = doc.createElement("button");
    button.type = "button";
    button.textContent = registered.has(agent.name) ? `${agent.name} (profile saved)` : agent.name;
    button.disabled = registered.has(agent.name);
    button.title = agent.executable;
    button.addEventListener("click", () => {
      buttons.forEach((choice) => { choice.disabled = true; });
      error.textContent = "";
      void select(agent).catch((cause: unknown) => {
        error.textContent = errorMessage(cause);
        buttons.forEach((choice, index) => {
          const agent = agents[index];
          choice.disabled = agent !== undefined && registered.has(agent.name);
        });
      });
    });
    section.append(button);
    return button;
  });

  const fallback = doc.createElement("button");
  fallback.type = "button";
  fallback.className = "setup-secondary";
  fallback.textContent = "Указать свой путь";
  fallback.addEventListener("click", custom);
  section.append(fallback, error);
  mountSetup(host, section);
}

function mountSetup(host: HTMLElement, panel: HTMLElement): void {
  host.querySelector(".workspace-setup")?.remove();
  host.querySelector(".workspace-empty")?.remove();
  host.prepend(panel);
}

function errorMessage(cause: unknown): string {
  return (
    cause !== null && typeof cause === "object"
    && "message" in cause && typeof cause.message === "string"
  ) ? cause.message : String(cause);
}
