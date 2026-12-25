# Bring the window layout into an existing Django app

Start with one page. Keep your base template, URL configuration, models and migrations. Use [templates/base.html](../templates/base.html) to see how the header, messages, content and footer fit together.

## Try one panel

Load [static/css/dialup.css](../static/css/dialup.css) on a test page. Wrap the page in one `#dialup` container. Keep a skip link pointing to a focusable main landmark such as `<main id="main" class="shell" tabindex="-1">`. Put this panel inside the main landmark, below the page heading. Replace `home` with your own named route.

```django
<section class="window compact" aria-labelledby="review-heading">
  <div class="titlebar yellow">Review</div>
  <div class="body stack">
    <h2 id="review-heading">Ready to continue?</h2>
    <div><a class="button primary" href="{% url 'home' %}">Return home</a></div>
  </div>
</section>
```

## Choose what the host owns

- **Styles.** The stylesheet defines global resets, palette variables and generic classes including `.stack` and `.hero`. Scope or prefix conflicting selectors in your stylesheet and update the markup together. Keep the container queries, focus outlines and reduced motion rules. Preserve the [license](../LICENSE) when copying code.
- **Theme.** The panel works without JavaScript. If your app manages `data-theme`, omit [theme.js](../static/js/theme.js) and the starter’s palette buttons. You can still defer [dialup.js](../static/js/dialup.js) for the demos. It changes the palette only when `#dialup` contains a `[data-mode]` or `[data-colour]` button. To restore the starter palette before paint, load `theme.js` before the stylesheet.
- **Routes and forms.** Map links such as `workspace`, `accounts:login` and `billing:plans` to existing views. Preserve sign-in redirects, session draft recovery, ownership checks, form errors, CSRF tokens, checkout POST fields and webhook handling. Keep existing page script blocks and event hooks.

## Check before rollout

1. At 320, 390 and 768 pixels wide, check for horizontal overflow, clipped text and fixed bars covering actions. Aim for 44-pixel touch targets.
2. Tab through the skip link, navigation and panel. Check visible focus and reduced motion.
3. Start a guest draft, sign in and reopen it. Verify checkout in a test environment and confirm that refreshing preserves the correct access level.
