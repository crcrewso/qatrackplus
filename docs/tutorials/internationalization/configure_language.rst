.. _configure_language:

Configuring the Languages Your Site Offers
==========================================

This page is for administrators who want to choose which languages a QATrack+ site
offers. To translate QATrack+ into a new language, see :ref:`add_language`.

Choosing the Languages
----------------------

QATrack+ offers the languages in its ``LANGUAGES`` setting and no others. The default
list holds every translation that comes with QATrack+. To offer fewer, or to add one of
your own, set the whole list in ``qatrack/local_settings.py`` and restart QATrack+:

.. code-block:: python

    LANGUAGES = [
        ('en', 'English'),
        ('fr', 'Français'),
    ]

The codes are Django's. The table in :ref:`add_language` lists the common ones, and the
folder each one needs. The menu shows Django's own name for each language, not the name
in this list.

How QATrack+ Picks a Language
-----------------------------

For each user, QATrack+ uses the first of these that is in ``LANGUAGES``:

1. the language they last chose from the menu, which their browser remembers (see
   ``LANGUAGE_COOKIE_AGE`` in :ref:`qatrack-config`)
2. the language their browser asks for
3. ``LANGUAGE_CODE``, the site's default

.. note::

    **An upgrade that adds a language can change what some users see.** If their browser
    asks for that language, they get it without choosing it. They can switch back from
    the menu. To keep an upgrade from adding languages, set ``LANGUAGES`` in
    ``local_settings.py`` as above.

Troubleshooting
---------------

**The language isn't in the menu:**

- Check that it is in ``LANGUAGES``. If ``local_settings.py`` sets ``LANGUAGES``, that
  list replaces the default one.
- Restart QATrack+ after changing the settings.

**The language is in the menu, but the text isn't translated:**

- Check that ``qatrack/locale/<folder>/LC_MESSAGES/`` holds a ``django.mo`` file, and
  that the folder is named as in the table in :ref:`add_language`, for example ``fr_CA``
  for ``fr-ca``.
- Run ``python manage.py check_translations``. It reports missing and out-of-date
  ``.mo`` files, and how much of each language is translated.
- If only form errors and admin pages are untranslated, Django may not know the code you
  used.
