const form = document.getElementById("contactForm");
const msg = document.getElementById("contactMsg");
const btn = document.getElementById("contactSend");

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  msg.className = "form-msg";
  msg.textContent = "";
  if (!form.reportValidity()) return;

  btn.disabled = true;
  btn.textContent = "...";
  try {
    const res = await fetch("/api/contact", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: form.name.value,
        email: form.email.value,
        message: form.message.value,
        website: form.website.value,
      }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `خطأ ${res.status}`);
    form.reset();
    msg.className = "form-msg ok";
    msg.textContent = "تم إرسال رسالتك. شكراً لك.";
  } catch (err) {
    msg.className = "form-msg bad";
    msg.textContent = err.message;
  } finally {
    btn.disabled = false;
    btn.textContent = "إرسال الرسالة";
  }
});
