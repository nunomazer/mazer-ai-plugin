---
name: writing-php-comments
description: Use when writing or editing PHP, Blade, or Twig code, or planning PHP implementation work — keeps comments minimal and DocBlocks limited to what PHPStan and contracts genuinely require, emphasising judgement of real necessity over mechanical rules.
---

# Writing PHP Comments

Apply when writing or editing PHP, Blade, or Twig code in any project under
this marketplace, or when planning PHP implementation work.

## Default

**No comments, no DocBlocks.** A typical PHP/Blade/Twig file in this
marketplace contains zero comments and zero DocBlocks. The exceptions listed
below are genuinely rare — most code never needs any of them.

Enforcement is soft (no hook will block you), which means the responsibility
is entirely on you to *not* write the comment in the first place. Doubt is
not the threshold; necessity is.

## The core reflex

Before you type a comment or DocBlock, stop. Ask:

> *"Would a reader be unable to understand this code without this comment?"*

The honest answer is **almost always no**. If you're about to write a comment,
the prior probability that you're wrong is high. Defaulting to "don't write
it" is correct more than 95% of the time.

## Avoid

These are the patterns the marketplace explicitly rejects.

### Code translation in natural language

```php
// BAD (PT): // loop pelos usuários
// BAD (EN): // loop through users
foreach ($users as $user) { ... }

// BAD (PT): // retorna se vazio
// BAD (EN): // return if empty
if (empty($items)) { return; }
```

The loop and the return statement already say everything.

### DocBlock redundant with PHP native type hints

Even in public API/library code:

```php
// BAD — signature already says everything
/**
 * @param User $user
 * @return void
 */
public function send(User $user): void { ... }
```

### References to the current session, task, or PR

```php
// BAD: // fix do #ABC-123          → goes in commit message
// BAD: // added for the X flow    → goes in PR description
```

### References to AI session artifacts (specs, plans, design docs)

```php
// BAD: // per spec docs/superpowers/specs/2026-05-23-foo.md
// BAD: // see plan step 3
// BAD: // conforme análise no chat
```

These are evidence of AI sessions leaking into the codebase. Code must stand
on its own — spec/plan history lives in git, PRs, and spec files, not in
source.

### TODO / FIXME (even with ticket)

```php
// BAD: // TODO(ABC-1234): handle empty list
// BAD: // FIXME: race condition
```

Use the issue tracker. A TODO in code rots the moment the ticket is closed
or renamed.

### Meta tags with no semantic value

```php
// BAD: @author, @since, @copyright, @license
```

### Section separators inside files

```php
// BAD:
// ===== Validation =====
```

If a file needs separators, extract methods or classes.

### Archaeological comments without a why

```php
// BAD: // não mexer
// BAD: // importante
// BAD: // legacy
```

Either explain *why* in one short line, or remove.

## Rare exceptions

The cases below are the only situations where a comment or DocBlock is
justified. **They are rare.** Most files will not contain any.

### DocBlock that PHP cannot express natively

```php
/** @template T */
class Collection { ... }

/** @param array{id: int, name: string, email: string} $data */
public function fromPayload(array $data): User { ... }

/** @phpstan-return non-empty-string */
public function slug(): string { ... }
```

### Contract tags with semantic value

```php
/**
 * @throws InvoiceAlreadyPaidException when the invoice has already been settled
 * @deprecated since 2.5, use InvoiceService::issue() instead
 * @internal — do not call outside the billing package
 */
```

### External regulation or non-obvious API quirk

```php
// LGPD art. 18 — masked CPF cannot be unmasked once stored
// Stripe returns 200 with body.error on retryable failures; not an HTTP 4xx/5xx
```

## Applies to

- `.php`
- `.blade.php` (Laravel views)
- `.twig`

Anywhere PHP, Blade, or Twig code exists in projects under this marketplace.

## Language (for the rare occasion you write a comment)

On the rare occasion a comment passes the necessity test, write it in the
language already used by the project's existing code:

- If existing comments are in English → write in English
- If existing comments are in Portuguese → write in Portuguese
- If there are no existing comments → follow the project's documentation /
  README language

Do not mix languages within a single file.

## What to do when you're tempted to comment

Before writing a comment, try in order:

1. **Rename** a variable or method until the code reads as the comment would
   have
2. **Extract** a private method whose name *is* the comment
3. **Move** the explanation to the commit message or PR description
4. If none of the above work *and* the WHY is genuinely non-obvious — write
   a single short line, no preamble, no fluff

## Final check

After writing any code, re-read for comments and DocBlocks. For each one:

- Does it say WHAT the code does? → remove
- Does it reference session/task/spec/plan context? → remove
- Is it a meta tag (`@author`, `@since`, etc.)? → remove
- Does it survive the "future reader without my context" test? → keep

When in doubt — don't write it.
**When NOT in doubt — also probably don't write it.** The bar is not "is
this reasonable to comment?" but "is the code incomplete without it?"
