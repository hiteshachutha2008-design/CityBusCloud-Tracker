/* Shared UI utilities for City Bus Route Tracking & Alert System */

document.addEventListener("DOMContentLoaded", () => {
  // Demo credential autofill button on login page
  const demoFillBtn = document.getElementById("fillDemoCreds");
  if (demoFillBtn) {
    demoFillBtn.addEventListener("click", () => {
      const emailInput = document.getElementById("loginEmail");
      const passwordInput = document.getElementById("loginPassword");
      if (emailInput && passwordInput) {
        emailInput.value = "demo@citybus.local";
        passwordInput.value = "Demo@1234";
        emailInput.focus();
      }
    });
  }

  // Client-side password match validation on registration form
  const registerForm = document.getElementById("registerForm");
  if (registerForm) {
    registerForm.addEventListener("submit", (event) => {
      const pwd = document.getElementById("regPassword");
      const confirmPwd = document.getElementById("regConfirmPassword");
      const feedback = document.getElementById("passwordMatchFeedback");
      if (pwd && confirmPwd && pwd.value !== confirmPwd.value) {
        event.preventDefault();
        confirmPwd.classList.add("is-invalid");
        if (feedback) {
          feedback.textContent = "Passwords do not match.";
        }
      }
    });
  }
});
