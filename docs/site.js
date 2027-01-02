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
  const miss = screen.querySelector("#miss");
  const unconfirmed = screen.querySelector("#unconfirmed");
  const review = screen.querySelector("#review");
  const retry = screen.querySelector("#retry");
  const resend = screen.querySelector("#resend");
  const resent = screen.querySelector("#resent");
  const sentTime = screen.querySelector("#sent-time");
  const cancel = screen.querySelector("#cancel-retry");
  const lateAck = screen.querySelector("#late-ack");
  const late = screen.querySelector("#late");
  const restart = screen.querySelector("#restart");

  function showStep(step) {
    for (const panel of [pending, unconfirmed, retry, late, received]) {
      panel.hidden = panel !== step;
    }
    const failed = step === unconfirmed || step === retry;
    const delivered = step === late || step === received;
    lateAck.hidden = !failed;
    mark.textContent = failed ? "×" : delivered ? "✓" : "●";
    mark.classList.toggle("failed", failed);
    mark.classList.toggle("delivered", delivered);
    step.focus();
  }

  screen.addEventListener("keydown", (event) => {
    if (event.isComposing || event.altKey || event.ctrlKey || event.metaKey) return;
    if (event.key === "Enter" && event.repeat) {
      event.preventDefault();
      return;
    }
    if (event.key === "Escape" && !retry.hidden) {
      event.preventDefault();
      cancel.click();
    }
    if (event.key !== "Enter") return;
    // Let buttons handle their own Enter key, especially Cancel and Start over.
    const action = event.target === draft ? send : event.target === unconfirmed ? review :
      event.target === retry ? resend : null;
    if (action) {
      event.preventDefault();
      action.click();
    }
  });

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
  send.addEventListener("click", () => {
    sent.textContent = draft.value.trim();
    sentTime.textContent = new Date().toTimeString().slice(0, 5);
    composer.hidden = true;
    outgoing.hidden = false;
    showStep(pending);
  });
  deliver.addEventListener("click", () => showStep(received));
  miss.addEventListener("click", () => showStep(unconfirmed));
  review.addEventListener("click", () => showStep(retry));
  cancel.addEventListener("click", () => showStep(unconfirmed));
  lateAck.addEventListener("click", () => showStep(late));
  resend.addEventListener("click", () => {
    if (retry.hidden) return;
    resent.hidden = false;
    miss.hidden = true;
    showStep(pending);
  });
  restart.addEventListener("click", () => {
    conversation.hidden = true;
    outgoing.hidden = true;
    retry.hidden = true;
    hint.hidden = true;
    draft.value = "";
    send.disabled = true;
    sent.textContent = "";
    sentTime.textContent = "";
    composer.hidden = false;
    resent.hidden = true;
    miss.hidden = false;
    recipients.hidden = false;
    contact.focus();
  });
  screen.hidden = false;
})();
