.. _add_language:

How to Add a New Language to QATrack+
=====================================

This tutorial will guide you through the process of adding a new language to QATrack+. 
This process involves extracting translatable strings, translating them, compiling them, then configuring 
the system to use the new language.

Prerequisites
-------------

- QATrack+ development environment set up
- Python 3.12+ and uv package manager installed
- Translation tools installed (see below)

Choosing the Language Code
--------------------------

QATrack+ names languages the way Django does. Django translates its own messages,
such as form errors and much of the admin pages, under those names, so a code it
doesn't know leaves them untranslated. Django's codes are in the ``LANGUAGES`` list of
its `default settings
<https://github.com/django/django/blob/stable/4.2.x/django/conf/global_settings.py>`__.

The code is written one way in settings and another way for the folder and the
``makemessages`` and ``compilemessages`` commands:

======================  ================  ====================
Language                Code in settings  Folder and commands
======================  ================  ====================
French                  ``fr``            ``fr``
French (Canada)         ``fr-ca``         ``fr_CA``
Spanish                 ``es``            ``es``
German                  ``de``            ``de``
Italian                 ``it``            ``it``
Portuguese              ``pt``            ``pt``
Portuguese (Brazil)     ``pt-br``         ``pt_BR``
Japanese                ``ja``            ``ja``
Korean                  ``ko``            ``ko``
Russian                 ``ru``            ``ru``
Chinese (Traditional)   ``zh-hant``       ``zh_Hant``
Chinese (Simplified)    ``zh-hans``       ``zh_Hans``
======================  ================  ====================

Use the general code unless your translation is written for one region.

**Regional versions**

A region can have its own version beside the general one, as ``fr-ca`` does beside
``fr``. Django doesn't list ``fr-ca``, but it finds ``fr`` from the first part of the
code, so a string missing from ``fr-ca`` is shown in ``fr``.

That doesn't work for regional Chinese codes such as ``zh-hk`` or ``zh-mo``: what they
are missing, including Django's own messages, is shown in the site's default language,
not in ``zh-hant``. Start one of those from a complete copy of the general version.

Step 1: Generate Translation Files
----------------------------------

First, you need to extract all translatable strings from your codebase using Django's 
``makemessages`` command:

.. code-block:: bash

    # Generate Django template and Python file translations messages
    python manage.py makemessages -l es

Replace ``es`` with your language's folder name from the table above (e.g., ``de`` or
``zh_Hant``).

This command will:

* Create a new directory structure: ``qatrack/locale/es/LC_MESSAGES/``
* Generate a ``django.po`` file
* Extract all strings marked for translation in your code

To extract the messages from JavaScript files, we run:

.. code-block:: bash

    # Generate JavaScript file translations messages
    python manage.py makemessages -l es -d djangojs

As before, replace ``es`` with your language's folder name.

This command will:

* Generate a ``djangojs.po`` file in the ``qatrack/locale/es/LC_MESSAGES/`` directory
* Extract all strings marked for translation in the JavaScript files

Specifying the ``djangojs`` domain will have Django's ``makemessages`` command
search JavaScript files for translatable strings.

Step 2: Translate the Strings
-----------------------------

You now have two options for translating the strings:

**Option A: Manual Translation**
Use `Poedit <https://poedit.net/>`_ to easily edit the .po files.
Alternatively, you can edit the generated ``.po`` file manually using any text editor. Each entry looks like:

.. code-block:: po

    msgid "Welcome to QATrack+"
    msgstr ""

Change the ``msgstr ""`` to your translation:

.. code-block:: po

    msgid "Welcome to QATrack+"
    msgstr "Bienvenido a QATrack+"

**Option B: Automated Translation**
Use the included translation script with Google Translate:

.. code-block:: bash

    # Install translation dependencies (if not already installed)
    uv pip install -e ".[translations]"

    # Translate using the script
    python scripts/translation.py translate es

The script will:

* Automatically translate all strings to your target language
* Preserve format variables like ``%(name)s`` and ``{variable}``
* Skip non-translatable content (numbers, punctuation, etc.)

The script uses one code for both the folder and Google Translate, so it only works
where the two are the same, as for ``es``. It can't be used for Chinese or for regional
versions.

**Important**: Even with automated translation, manual review and editing will likely still be necessary. 
Always review the results for accuracy, especially:

* Technical terms and medical terminology
* Context-specific language that may not translate well
* Formatting and special characters that may not transfer correctly

Step 3: Compile the Translations
--------------------------------

Once you have translated the strings, compile them into Django's binary format:

.. code-block:: bash

    # Compile all languages
    python manage.py compilemessages

    # Or compile a specific language
    python manage.py compilemessages --locale=es

This creates the ``.mo`` files that Django uses at runtime. QATrack+ keeps them in the
repository, so commit them with the ``.po`` files. The test suite fails if one is
missing or out of date.

Checking what is actually translated
------------------------------------

``compilemessages`` tells you it succeeded, not how much of the interface is now in
your language. ``check_translations`` answers that:

.. code-block:: bash

    python manage.py check_translations

It reports, for every language in your ``LANGUAGES`` setting, how many strings are
translated and how many fall back to English, and whether any compiled ``.mo`` is
older than the ``.po`` it came from:

.. code-block:: text

    Languages offered by LANGUAGES (source language: en)
      en      English                the language the strings are written in
      fr      Français                2027 / 2027  translated (100%)
      es      Español                 1136 / 2027  translated (56%)  -  891 fall back to en

    Compiled catalogues (.mo) against their sources (.po)
      every .po has a .mo compiled from that exact source

To see which strings are still missing for one language:

.. code-block:: bash

    python manage.py check_translations --missing es
    python manage.py check_translations --missing es --limit 0   # list them all

.. note::

    A count below 100% is not necessarily a problem — it means those strings fall
    back to English. A **stale** ``.mo``, however, means your translated ``.po`` is
    not what the running application is serving, which is reported separately and is
    worth acting on.

    Two things make a ``.po`` look more complete than it is. ``msgfmt`` excludes
    entries marked *fuzzy* by default, so a file can appear finished while the
    compiled catalogue serves far less; and entries with a message context are keyed
    separately, so the same text can need translating more than once.
    ``check_translations`` counts what the ``.mo`` actually provides, not what the
    ``.po`` appears to contain.

Step 4: Offer the Language
--------------------------

QATrack+ only offers the languages listed in the ``LANGUAGES`` setting. A folder in
``qatrack/locale`` is not enough.

* **To contribute the language to QATrack+**, add it to ``LANGUAGES`` in
  ``qatrack/settings.py``, with its code from the table above:

  .. code-block:: python

      LANGUAGES = [('en', 'English'), ('fr', 'Français'), ('es', 'Español'), ('de', 'Deutsch')]

* **To use it on your own site only**, set ``LANGUAGES`` in ``local_settings.py``
  instead. See :ref:`configure_language`.

Known Issues
------------

**String Extraction Coverage**

We are aware that not all user-facing strings in QATrack+ are currently being 
caught by Django's ``makemessages`` command. This can happen for various reasons:

- **Dynamic strings**: Some text is generated programmatically and not marked for translation
- **Template variables**: Some strings are passed as variables and not directly in templates
- **JavaScript strings**: Client-side text may not be properly marked for translation
- **Database content**: User-generated content stored in the database
- **Third-party packages**: Some dependencies have strings that aren't marked for translation

**What We're Doing**

We are actively working to improve string extraction coverage by:
- Reviewing and updating model fields and configurations with proper translation decorators
- Adding translation markers to dynamic content generation
- Improving JavaScript internationalization support
- Working with the community to identify and fix missing translations

**Current Status**

While we work on improving coverage, the current translation system will capture 
the majority of static user interface text. You may notice some strings remain 
in English - this is expected and will be addressed in future updates.

**Reporting Missing Strings**

If you notice specific strings that aren't being translated, please:
1. Check if the string appears in the generated ``.po`` file
2. If not, the string may need to be marked for translation in the source code
3. Consider reporting the issue on our GitHub repository so we can improve coverage

Contributing Your Translations
------------------------------

Once you have translated a new language, we encourage you to contribute your work
back to the QATrack+ community. This helps us make the platform more accessible to
users around the world.

You can contribute in several ways:

1.  **GitHub Pull Request**
    If you are comfortable with Git and GitHub, the best way to contribute is by
    creating a pull request. This allows us to review and merge your changes
    efficiently.
    
    Please make sure your pull request:

    - starts from the ``develop`` branch, and targets it
    - includes the ``.po`` and the compiled ``.mo`` files
    - adds the language to ``LANGUAGES`` in ``qatrack/settings.py``
    - adds a release note (see ``changes/README.md``)
    - says whether AI or machine translation was used
    - says who checked the clinical terms, such as tolerance, action level and return
      to service. If nobody has yet, say so and we'll look for someone who can.

    **If You Are Not Familiar with Pull Requests, Here's an Overview:**
    
    - **GitHub Pull Request Guide**: `Creating a pull request <https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/proposing-changes-to-your-work-with-pull-requests/creating-a-pull-request>`_
    - **Fork and Clone**: `Forking a repository <https://docs.github.com/en/get-started/quickstart/fork-a-repo>`_
    - **Git Basics**: `Git Handbook <https://guides.github.com/introduction/git-handbook/>`_

2.  **GitHub Discussions**
    If you are not familiar with pull requests, you can share your translated
    `.po` file in our GitHub Discussions forum. We can then integrate it
    into the project.

    `QATrack+ GitHub Discussions <https://github.com/qatrackplus/qatrackplus/discussions>`__

3.  **Google Group**
    You can also share your translations or ask for help on our Google Group.

    `QATrack+ Google Group <https://groups.google.com/g/qatrack>`__

We appreciate your contributions to QATrack+!
