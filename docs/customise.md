# Turn the starter into your app

Keep the account, billing and communication apps separate from your product. The example product lives in `pages/`. A new repository created from this template gets its own database, settings, customers and consent records.

If you already have a Django project, start with [one panel in your existing layout](existing-app.md).

## Change the brand

1. Set `DJANGO_SITE_NAME` in the environment and restart. The header, account email subjects and page titles share this value.
2. Edit the introduction in `templates/home.html`. Replace the source link, description and footer in `templates/base.html`. Change the artwork in `static/art/` and the three palettes in `static/css/dialup.css`. The paper, ink, borders, accent fills and focus outlines are CSS variables.
3. Keep the header flag and currency selector, main landmark, messages, policy links and cookie dialog in the base template. Retain the **Cookie settings** footer link so a visitor can change their mind on any page, including without JavaScript. Avoid third-party fonts or embeds that make requests before consent.
4. Update the offer on the [plans screen](../billing/templates/billing/plans.html), the newsletter wording, sender identity and all legal notices. Revisit consent versions if the purpose changes.

## Keep one example

The trip and album tabs are two collections in [pages/catalog.py](../pages/catalog.py). They share one renderer. Remove one collection or change its items to try another product. Keep keys unique and stable. A saved item points to that key, so reusing a retired key would change what existing members see. Add a data migration when retiring saved data. Update the corresponding browser tests and display names.

For production data, replace the catalogue with your own models. Keep private querysets scoped to the requesting user, add indexes for your access patterns, validate submitted identifiers on the server and protect every state change with CSRF and POST. Include product data in deletion and retention tests.

## Add an independent app

Run `python manage.py startapp planner` in the activated environment. Add `"planner"` to `INSTALLED_APPS` in `config/settings.py` and `path("planner/", include("planner.urls"))` to `config/urls.py`, above the include for `pages.urls`.

`planner/urls.py`

```python
from django.urls import path
from . import views

app_name = "planner"
urlpatterns = [path("", views.planner, name="index")]
```

`planner/views.py`

```python
from django.shortcuts import render
from django.views.decorators.http import require_safe
from billing.access import paid_required


@paid_required
@require_safe
def planner(request):
    return render(request, "planner/index.html")
```

`planner/templates/planner/index.html`

```django
{% extends "base.html" %}
{% block title %}Journey planner · {{ site_name }}{% endblock %}
{% block content %}
<section class="window">
  <div class="titlebar yellow">planner.exe</div>
  <div class="body stack">
    <h1>Your journeys</h1>
    <p>Choose a destination to start your next trip.</p>
    <div><a class="button primary" href="{% url 'workspace' %}">My workspace</a></div>
  </div>
</section>
{% endblock %}
```

Add `"planner:index"` to `APP_PAGE_NAMES` in `config/settings.py`. This lets visitors return to the planner after changing region or cookie preferences and keeps its sign-in return path intact. Register only named, parameter-free pages that are safe to revisit with GET. Keep action endpoints and private verification links out of this list.

Add the link with `{% url 'planner:index' %}` in the navigation block. Use `@login_required` for free members. Public pages need neither access decorator. Use `has_paid_access(user)` for presentation and guard every paid endpoint independently. [The workspace and export views](../pages/views.py) demonstrate the distinction.

Run `python manage.py check` and open `/planner/`. Guests should reach sign-in and free members should see Plans. An active subscriber should see **Your journeys**. Check that a region change returns to the planner. Update the demo-specific tests in `checks/` and `pages/tests.py`, the [README](../README.md) badge and repository links, and the example copy when you replace the sample product.

If the sample product is entirely replaced, keep or update the named URLs `home`, `workspace` and `pro` referenced by shared navigation, sign-in redirects, plans and tests. Remove unused demo assets and sample copy. The example is one product per deployment with one subscription tier. A shared multi-tenant billing system requires its own membership and entitlement model.
