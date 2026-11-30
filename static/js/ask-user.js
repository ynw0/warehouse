(() => {
  "use strict";

  function questionCard(question, { answer, skip }) {
    const card = document.createElement("form");
    card.className = "ask-user-card";
    const heading = document.createElement("strong");
    heading.textContent = question.title;
    const details = document.createElement("p");
    details.textContent = question.question;
    const controls = document.createElement("div");
    controls.className = "ask-user-controls";
    const custom = document.createElement("textarea");
    custom.rows = 2;
    custom.maxLength = 2000;
    custom.placeholder = "输入你的回答";
    custom.setAttribute("aria-label", "自填回答");
    let options;
    if (question.options?.length) {
      options = document.createElement("select");
      options.setAttribute("aria-label", "选择回答");
      options.append(new Option("请选择", ""));
      for (const [index, option] of question.options.entries()) {
        options.append(new Option(option, String(index)));
      }
      options.append(new Option("其他（自填）", "custom"));
      controls.append(options);
      options.addEventListener("change", () => {
        custom.hidden = options.value !== "custom";
        custom.required = !custom.hidden;
        if (!custom.hidden) custom.focus();
      });
      custom.hidden = true;
    } else {
      custom.required = true;
    }
    controls.append(custom);
    const actions = document.createElement("div");
    actions.className = "ask-user-actions";
    const submit = document.createElement("button");
    submit.type = "submit";
    submit.className = "primary";
    submit.textContent = "提交回答";
    const defer = document.createElement("button");
    defer.type = "button";
    defer.textContent = "跳过";
    const error = document.createElement("p");
    error.className = "ai-confirm-error";
    error.setAttribute("role", "status");
    error.hidden = true;
    actions.append(submit, defer);
    controls.append(actions, error);
    card.append(heading, details, controls);

    async function settle(value) {
      submit.disabled = defer.disabled = true;
      error.hidden = true;
      try {
        if (value === null) await skip();
        else await answer(value);
        const result = document.createElement("p");
        result.textContent = value === null ? "已跳过" : "已回答：" + value;
        controls.replaceWith(result);
      } catch (failure) {
        error.textContent = failure.message || "提交失败，请重试";
        error.hidden = false;
        submit.disabled = defer.disabled = false;
      }
    }

    card.addEventListener("submit", event => {
      event.preventDefault();
      const selected = options?.value;
      const value = selected && selected !== "custom"
        ? question.options[Number(selected)] : custom.value.trim();
      if (!value) {
        error.textContent = "请选择或填写回答";
        error.hidden = false;
        return;
      }
      void settle(value);
    });
    defer.onclick = () => void settle(null);
    return card;
  }

  window.WarehouseAskUser = { questionCard };
})();
