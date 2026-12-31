(() => {
  "use strict";

  const image = document.getElementById("hero-demo");
  const toggle = document.getElementById("demo-toggle");
  if (!(image instanceof HTMLImageElement) || !(toggle instanceof HTMLButtonElement)) return;

  const poster = image.dataset.poster;
  const animation = image.dataset.animation;
  const duration = Number.parseInt(image.dataset.durationMs || "", 10);
  if (!poster || !animation || !Number.isFinite(duration) || duration <= 0) return;
  const playLabel = toggle.textContent;
  toggle.hidden = false;

  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  const connection = navigator.connection;
  let playing = false;
  let stopTimer = 0;
  const render = () => {
    const source = playing ? animation : poster;
    if (image.getAttribute("src") !== source) image.src = source;
    toggle.textContent = playing ? toggle.dataset.stop : playLabel;
  };
  const stop = () => {
    window.clearTimeout(stopTimer);
    stopTimer = 0;
    playing = false;
    render();
  };
  const play = () => {
    window.clearTimeout(stopTimer);
    playing = true;
    render();
    stopTimer = window.setTimeout(stop, duration);
  };

  toggle.addEventListener("click", () => {
    if (playing) stop();
    else play();
  });
  reducedMotion.addEventListener?.("change", (event) => {
    if (event.matches) stop();
  });
  connection?.addEventListener?.("change", () => {
    if (connection.saveData) stop();
  });

  if (!reducedMotion.matches && !connection?.saveData) play();
  else render();
})();

(() => {
  "use strict";

  const screen = document.querySelector(".practice-screen");
  if (!screen) return;
  const recipients = screen.querySelector("#recipients");
  const channel = screen.querySelector("#channel");
  const contact = screen.querySelector("#contact");
  const hint = screen.querySelector("#channel-hint");
  const conversation = screen.querySelector("#conversation");
  const composer = screen.querySelector("#composer");
  const draft = screen.querySelector("#draft");
  const send = screen.querySelector("#send");
  const outgoing = screen.querySelector("#outgoing");
  const sent = screen.querySelector("#sent");
  const mark = screen.querySelector("#mark");
  const pending = screen.querySelector("#pending");
  const deliver = screen.querySelector("#deliver");
  const received = screen.querySelector("#received");
  const restart = screen.querySelector("#restart");

  recipients.addEventListener("keydown", (event) => {
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
    event.preventDefault();
    (event.key === "ArrowDown" ? contact : channel).focus();
  });
  channel.addEventListener("click", () => {
    hint.hidden = false;
  });
  contact.addEventListener("click", () => {
    recipients.hidden = true;
    conversation.hidden = false;
    draft.focus();
  });
  draft.addEventListener("input", () => {
    send.disabled = !draft.value.trim();
  });
  draft.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.isComposing && !event.repeat) send.click();
  });
  send.addEventListener("click", () => {
    sent.textContent = draft.value.trim();
    composer.hidden = true;
    outgoing.hidden = false;
    mark.textContent = "●";
    mark.classList.remove("delivered");
    pending.focus();
  });
  deliver.addEventListener("click", () => {
    pending.hidden = true;
    deliver.hidden = true;
    mark.textContent = "✓";
    mark.classList.add("delivered");
    received.hidden = false;
    received.focus();
  });
  restart.addEventListener("click", () => {
    conversation.hidden = true;
    outgoing.hidden = true;
    received.hidden = true;
    hint.hidden = true;
    draft.value = "";
    send.disabled = true;
    sent.textContent = "";
    composer.hidden = false;
    pending.hidden = false;
    deliver.hidden = false;
    recipients.hidden = false;
    contact.focus();
  });
  screen.hidden = false;
})();
