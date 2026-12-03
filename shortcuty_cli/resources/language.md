# Shortcuty Script

Write Apple Shortcuts as indented text. The guide and examples work offline; checking and compiling use the Shortcuty server with your account API key.

    shortcuty docs --list-examples
    shortcuty docs --example greeting > greeting.shortcuty
    shortcuty check greeting.shortcuty
    shortcuty compile greeting.shortcuty -o greeting.shortcut
    shortcuty sign greeting.shortcut -o greeting-signed.shortcut

Set SHORTCUTY_API_KEY to your Shortcuty account API key, or set SHORTCUTY_COMPILER_TOKEN to select a different key for compiling. Use your environment rather than passing a key in a shell command. Compiling sends the relevant source to Shortcuty over HTTPS, returns an unsigned binary .shortcut, and does not execute it. Signing is separate.

## Writing a shortcut

    shortcut "Greeting":
        name = input.ask(prompt: "What is your name?", type: "Text")
        show("Hello, \(name)!")

Start the entry file with a shortcut declaration and indent its body. Put text in double quotes. Use \(name) to insert a value into text. Assign an action result to use it again. Actions may take positional or named arguments. Number, Text, Boolean, lists, and dictionaries are supported; an action's accepted inputs depend on the action.

## Text and dates

Use these complete examples: `shortcuty docs --example text-actions` and `shortcuty docs --example date-actions`.

    parts = text.split(input: "red,blue", separator: "Custom", custom_separator: ",")
    fixed = text.replace(input: "Red", find: "red", replacement: "Blue", regex: false, case_sensitive: false)
    upper = text.change_case(input: fixed, style: "UPPERCASE")

Split defaults to new lines; for a custom delimiter use both separator fields. Set the replace flags explicitly when case or regex behavior matters. Use `answer == ""` to compare a Text value with empty text. It is not interchangeable with a guard for a missing optional value.

    start = input.ask(prompt: "When did you start?", type: "Date")
    finish = now()
    minutes = dates.between(from: start, to: finish, unit: .minutes)
    label = dates.format(date: finish, date_style: .short, time_style: .short)

Call `now()` without a module prefix. Keep Date values for date actions and format them when displaying them. Date units such as `.minutes` are unquoted dot choices; text settings such as `"UPPERCASE"` are quoted.

## Collections and missing values

Lists are one-based: `items[1]` is the first item; `items[2:4]` includes both endpoints and has no runtime bounds check. Use `record["key"]` to look up a dictionary entry. Use `if let value = record["key"]:` to run a branch only when the key has a value, or `record["key"] ?? "Fallback"` to supply a default. The `json-lookup` example decodes JSON and guards a missing key. JSON text must be valid at runtime; the checker may warn about the Text-to-Dictionary conversion.

## Branches and loops

A colon starts a block. Keep `else` aligned with `if`; use two-space indentation for `match` and `switch` cases.

    shortcut "Score":
        score = input.number("Score", range: 0...100)
        if score >= 70:
            alert("Passing")
        else:
            alert("Keep practicing")

Use `for item in collection:` to iterate, or add `where CONDITION` to filter it. A filter keeps the original `repeat_index`. Use `repeat N:` for a fixed count. A `menu("Prompt"):` contains indented `case "Option":` blocks.

Use `repeat up to 5 until ready:` for bounded work. The limit must be a literal from 1 to 32. It tests before each active pass, skips later work once true, and does not catch runtime errors. `match state in ["pending", "done"]:` requires a case for every declared lowercase state and no default. An unknown value runs no branch. See `guarded-flow`.

## Projects and helpers

Put imports before the shortcut declaration and call the helper as `alias.function(...)`. Helpers use typed parameters, optional defaults, and a return type, for example `def double(value: Number, factor: Number = 2) -> Number:`. Keep files beside the entry or within its directory tree; a missing import reports a file lookup error. Use `shared NAME = literal` for a fixed value shared across project files, not a runtime result.

    mkdir recipe
    shortcuty docs --example recipe/Main > recipe/Main.shortcuty
    shortcuty docs --example recipe/math > recipe/math.shortcuty
    shortcuty compile recipe/Main.shortcuty -o recipe.shortcut

A .shortcutyproj manifest exports named files and text assets explicitly. A directory input must contain Shortcuty.shortcutyproj. A bare script uploads only its imports; use a manifest for text assets. Symlinks, files outside the project, and unlisted manifest files are not uploaded.

## Saving files

Use `files.save(item: note)` to let the user choose where to save it. Use `files.save(item: note, location: .shortcuts, destination: "Shortcuty-Note.txt", overwrite: false)` to save to the Shortcuts folder without requesting an overwrite. Don't combine `location` with `folder`. See `save-note` and `save-to-shortcuts`; actually saving may require permission on the device.

## Full reference

- [Language reference](https://studio.shortcuty.app/docs/language.md): expressions, settings, setup questions, triggers, and additional syntax.
- [Action reference](https://studio.shortcuty.app/docs/actions.md) and [action catalog JSON](https://studio.shortcuty.app/docs/actions.json): accepted named inputs, known choices, and app requirements.
- [Project manifest JSON schema](https://studio.shortcuty.app/docs/project.schema.json): explicit file and asset format.

## CLI tips

    shortcuty --json check greeting.shortcuty
    shortcuty compile greeting.shortcuty --force -o greeting.shortcut

Check mode reports errors and warnings without writing a file. Compile writes the output only on success and will not replace an existing file without --force. Warnings do not fail a build. Successful compilation does not guarantee that every action will run on every Apple device.
