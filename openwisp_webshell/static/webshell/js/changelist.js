"use strict";

django.jQuery(function ($) {
  const submitForm = $("<form>", { method: "post", target: "_blank" })
    .prop("hidden", true)
    .appendTo("body");
  const csrfInput = $("<input>", {
    type: "hidden",
    name: "csrfmiddlewaretoken",
  }).appendTo(submitForm);

  $(document).on("click", ".webshell-changelist-button", function () {
    submitForm.attr("action", $(this).attr("data-webshell-url"));
    csrfInput.val($(this).attr("data-csrf-token"));
    submitForm[0].submit();
  });
});
