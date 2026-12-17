# Documentation writing rules

The documentation must tell the reader how the system works and how to use it. Code names must not replace explanations.

The [API guide](API.md) describes the functions, commands, input fields, and results. The [README](../README.md) explains the product. The [design guide](DESIGN.md), [taxonomy guide](../TAXONOMY.md), and [sync guide](../SYNC.md) explain the system's design and operation.

## Use simplified technical English

Use the writing rules in [ASD-STE100, Issue 9](https://www.asd-ste100.org/assets/files/ASD-STE100_ISSUE9.pdf). Use the standard's dictionary for word meanings and parts of speech.

- Use one meaning for each word. Use one name for each item.
- Use short sentences. Give one instruction or one topic in each sentence.
- Use no more than 20 words in a procedural sentence. Use no more than 25 words in a descriptive sentence.
- Use active voice. Name the person, function, or process that does the action.
- Use commands for procedures. Use descriptive sentences to explain how a function works.
- Keep articles such as “the” and “a.” Do not remove them to shorten a sentence.
- Do not use contractions, slang, or jargon.
- Use lists when a sentence would contain many conditions or actions.
- Give each paragraph one topic. Use no more than six sentences in a paragraph.
- Use approved words with their approved meanings and parts of speech. For example, use “do a check,” not “check,” as an action.

Software names and JSON keys are technical terms. Keep the names that the code uses. Explain each necessary term before using it in a description.

## Explain the action first

Use “The function uses the supplied value.” Do not add “verbatim,” “unchanged,” or “exactly as supplied.” If the function changes a value, describe that action.

Use “If no date is provided, the function uses today's date.” Put unusual accepted values in a separate technical note.

The field `standing` tells the system how to treat a fact. The value `binding` marks a rule to follow. The value `proposed` marks a suggestion. The value `rejected` excludes the fact from rule lists. Search can still show a rejected fact.

The field `actor` names the person or agent associated with the statement. The field `writer` names the process that submits the record. These names are labels. They do not identify an authenticated person or prove approval.

Define other system terms in the same way. For example, a partition is a separate data area for a project. A projection is a searchable copy built from the log.

## Describe what the code does

The source docstring must start with the function's purpose. Add `Args`, `Returns`, `Raises`, and `Notes` sections when they give useful information.

| Question | Information to give |
| --- | --- |
| What does the function do? | Its action and the data area that it uses. |
| What does it need? | Required fields, accepted values, and defaults. |
| What does it return? | Result fields, their order, and empty results. |
| What can fail? | Errors and the conditions that cause them. |
| What does it change? | Input objects, files, saved records, and external systems. |
| What remains after failure? | Records already saved and files already changed. |
| What happens when operations overlap? | Which operations use a lock and which need coordination. |
| Why does it work this way? | A reason that the code alone does not show. |

Keep important limits. State them as facts about the operation. For example, “A later rebuild failure does not remove the saved record.”

Do not turn a design goal into a code feature. A brief lists rules but does not stop an action. A checksum finds some data damage but does not identify the writer. Removing content from the live log does not remove backup copies.

Describe an all-or-nothing operation in those words. Do not leave terms such as “atomic,” “durable,” or “consistent snapshot” unexplained.

## Use source comments where they help

[Oracle's Javadoc guidance](https://www.oracle.com/java/technologies/javase/writing-doc-comments.html) describes how to document inputs, results, errors, and boundary conditions. Apply that method to Python docstrings. Do not use Java syntax in Python.

The [public Code Complete Chapter 32 preview](https://www.oreilly.com/library/view/code-complete-2nd/0735619670/ch32.html) connects readable code with useful comments. The full chapter was not used for this guide.

Use clear names and direct control flow. Use a comment to explain a reason, required order, or assumption that is not clear from the code. Do not repeat each assignment in a comment.

Link the API guide to the source for detailed behavior. Do not copy the same algorithm into several guides.

## Review each change

For a behavior change, update the source docstring, API guide, and tests together. Include empty inputs, invalid inputs, repeated requests, and failures after a write.

For a documentation-only change:

1. Compare the function signatures and command options with the code.
2. Do the tests. Record which tests ran and which used substitutes for dependencies.
3. Run the examples with fictional data in temporary directories.
4. Compare the Python code before and after the change. Ignore only comments and docstrings in this comparison.
5. Do the Python compilation and shell syntax checks.
6. Run `git diff --check`.
7. Do a check of links and source references.
8. Read the text for meaning. A sentence-length check cannot show that a sentence is useful or correct.

Use the [contributor checklist](../CONTRIBUTING.md) before opening a pull request. Run verification with disposable data. Inspect the reported check results, not only the command's exit code.
