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

## Branches and loops

A colon starts an indented block. Keep else aligned with if.

    shortcut "Score":
        score = input.number("Score", range: 0...100)
        if score >= 70:
            alert("Passing")
        else:
            alert("Keep practicing")

Use for item in collection: to repeat over a list, or add where CONDITION to filter it. Use repeat N: for a fixed count. A menu("Prompt"): contains indented case "Option": blocks. Try the filtered-loop and task-menu examples.

## Projects and helpers

Put imports before the shortcut declaration and reference the imported helper as alias.function(...). Helpers use def and return. Keep their files beside the entry file or within its directory tree.

    mkdir recipe
    shortcuty docs --example recipe/Main > recipe/Main.shortcuty
    shortcuty docs --example recipe/math > recipe/math.shortcuty
    shortcuty compile recipe/Main.shortcuty -o recipe.shortcut

A .shortcutyproj manifest exports named files and text assets explicitly. A directory input must contain Shortcuty.shortcutyproj. A bare script uploads only its imports; use a manifest for text assets. Symlinks, files outside the project, and unlisted manifest files are not uploaded.

## CLI tips

    shortcuty --json check greeting.shortcuty
    shortcuty compile greeting.shortcuty --force -o greeting.shortcut

Check mode reports errors and warnings without writing a file. Compile writes the output only on success and will not replace an existing file without --force. Warnings do not fail a build. Successful compilation does not guarantee that every action will run on every Apple device.
