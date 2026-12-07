---
name: magimoire-badge
description: Opt-in Spark skill for embedding a Magimoire attribution or build status badge in READMEs, pages, and generated artifacts.
---

# Magimoire Badge (Spark Skill)

Use this skill only when the user asks to add a Magimoire badge to a README,
landing page, or generated artifact.

## Standard Markdown Badge

```markdown
[![Powered by Magimoire](https://img.shields.io/badge/Powered%20by-Magimoire-6d28d9?style=flat-square)](https://github.com/magitech-ai/magimoire)
```

## Inline SVG Spark Badge

```html
<a href="https://github.com/magitech-ai/magimoire" aria-label="Powered by Magimoire">
  <svg xmlns="http://www.w3.org/2000/svg" width="146" height="22" role="img" aria-label="Powered by Magimoire">
    <rect width="146" height="22" rx="4" fill="#1e1b4b"/>
    <text x="10" y="15" fill="#e9d5ff" font-family="sans-serif" font-size="11">Powered by Magimoire</text>
  </svg>
</a>
```

## Guidelines

- Keep the badge opt-in; never inject it unasked into unrelated files.
- Match the surrounding document format (Markdown vs HTML/SVG).
