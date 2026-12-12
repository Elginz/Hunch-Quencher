# Sheet schema

`init-sheet` creates these two tabs in the spreadsheet named by
`spreadsheet_id` (or the equivalent CSV files under `output/`). If you already
have a sheet with the same layout, the agent simply appends to it.

## Tab 1: `Topic Backlog & Research Drafts`

Two header rows (a title row and the column names). Data starts on **row 3**.
The writer skips the first two rows when it looks for `#Rnn` IDs and
`Queued` topics.

| Col | Header | Written by | Content |
| --- | --- | --- | --- |
| A | Topic ID | agent | `#R01`, `#R02`, ... Highest existing number + 1. You may pre-fill IDs on queued rows. |
| B | Topic | you or agent | Short descriptive title |
| C | Personal Context / Angle | you or agent | The raw hypothesis, thought, or personal angle |
| D | Status | you and agent | `Queued` -> `Researched & Drafted` (agent) -> `Posted` (you) |
| E | Date | agent | ISO date of the research run |
| F | Key Findings | agent | `[Hypothesis Check: <VERDICT>]` summary block (`Your Hypothesis`, `What Holds Up vs. Where It Needs Nuance`, `Overlooked / Non-Obvious Fact`, `Researchers' Conclusion`) + numbered findings |
| G | Verified Sources (Papers & Articles) | agent | Markdown bullets `- [Title (Venue, YYYY - HTTP 200 verified)](url)` |
| H | Option A Draft (Personal Bridge) | agent | Full post text (120-250 words) |
| I | Option B Draft (Technical Breakdown) | agent | Full post text (120-250 words) |
| J | Suggested Visual | agent | Concrete, safe photo or diagram idea |
| K | Voice & Confidentiality Audit | agent | `PASS (...)` summary with hypothesis verdict, triangulated source counts, and word counts |

Row placement rules:

1. Payload `topic_id` (or `replace_topic_id`) set -> that row is overwritten.
2. Otherwise the first `Queued` row whose Topic matches the new topic
   (substring either way, or at least 60 % shared keywords) is filled in and
   keeps its ID.
3. Otherwise a new row is appended with the next free `#Rnn`.

## Tab 2: `Post Schedule & Content Plan`

One header row. Data starts on **row 2**. Rows are only added when the
payload has `"add_to_schedule": true`.

| Col | Header | Content |
| --- | --- | --- |
| A | Post ID | `Post #01`, `Post #02`, ... |
| B | Post Date | Payload `post_date` or the run date |
| C | Time Window | Payload `time_window` or `default_time_window` + `timezone_label` from settings |
| D | Post Type | `Research & Engineering Reflection (#Rnn)` unless overridden |
| E | Reflection Angle | Short description of the angle |
| F | Title | Payload `post_title` or the topic |
| G | Date & Type Note | `YYYY-MM-DD | Research & Hands-On Reflection` |
| H | Hook (First 2 Lines) | First two lines of the chosen draft |
| I | Full Draft | Option A or B (`schedule_option`) |
| J | Tags & Hashtags | Payload `tags_hashtags` or `default_tags_hashtags` |
| K | Sources | Same bullets as backlog column G |
| L | Visual / Notes | Suggested visual, or the audit summary |

## Payload keys accepted by `write-to-sheet`

| Key | Required | Notes |
| --- | --- | --- |
| `topic`, `option_a`, `option_b` | yes | Both drafts must pass `voice-audit` (120-250 words, `>= 2` sources, plain-English study setup, verified metrics, zero em dashes) |
| `hypothesis_verdict` | recommended | `HYPOTHESIS SUPPORTED`, `HYPOTHESIS PARTIALLY SUPPORTED`, or `HYPOTHESIS WRONG` |
| `user_hypothesis`, `comparison_summary`, `overlooked_fact`, `their_conclusion` | recommended | Automatically formatted into the `[Hypothesis Check]` block at the top of `Key Findings` |
| `context`, `findings`, `sources` (or `papers` + `articles`), `visual` | recommended | Free text (Markdown is fine) |
| `topic_id`, `replace_topic_id` | no | Overwrite a specific row |
| `date` | no | Defaults to today |
| `add_to_schedule`, `schedule_option` (`A`/`B`) | no | Adds a schedule row |
| `post_id`, `post_date`, `post_title`, `time_window`, `post_type`, `reflection_angle`, `tags_hashtags` | no | Schedule row overrides |
| `safety_check` | no | Replaces the generated audit summary text |
| `spreadsheet_id` | no | Overrides settings for this call |
| `force` | no | Skips the audit gate. Do not use. |
