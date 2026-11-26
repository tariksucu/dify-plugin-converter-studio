# Converter Studio

Convert files in Dify agents, chatflows and workflows with [Converter Studio](https://converter.studio):
video, audio, images, PDFs, documents, e-books, subtitles, data and archives, 67 formats in all.
Read the text of scanned PDFs and photos with text recognition (OCR), and make PDFs smaller. Files
come in as Dify files (or links) and the results go back as Dify files.

- **Author:** [Converter Studio](https://converter.studio) · support@converter.studio
- **Source:** [github.com/tariksucu/dify-plugin-converter-studio](https://github.com/tariksucu/dify-plugin-converter-studio)
- **API documentation:** [converter.studio/developers](https://converter.studio/developers)

## Tools

| Tool                   | What it does                                                                                                                                                                                                                                                                                |
| ---------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Convert File**       | Converts a file to another format, for example DOCX → PDF, PDF → DOCX, HEIC → JPG, PNG → WebP, MOV → MP4, MP4 → MP3, XLSX → CSV or EPUB → PDF. Returns the converted file; a plain-text result also comes back as the text.                                                                 |
| **Extract Text (OCR)** | Takes the text of a PDF, a document, a photo, an e-book, a spreadsheet or a presentation, for an LLM: Word, OpenDocument, RTF and HTML documents as Markdown (headings and tables kept), scans and photos with text recognition (19 languages, or automatic). Returns the text, and a file. |
| **Compress PDF**       | Makes a PDF smaller at a light, balanced or strong level, and says how much smaller it got.                                                                                                                                                                                                 |
| **List Formats**       | Lists the formats Converter Studio converts right now and what each one converts to, or only what one format converts to. Costs no credits.                                                                                                                                                 |
| **Get Conversion**     | Gets a conversion by its ID: for conversions that take longer than a tool waits, and to start one that waits for a go-ahead because it costs more than Max Credits.                                                                                                                         |

Each tool takes the file as **File** (a Dify file variable, or a file from the chat) or as **File URL**
(a public link to one file: direct links and Google Drive, Dropbox and OneDrive share links work;
Converter Studio downloads it itself).

## Setup

1. Install **Converter Studio** from the [Dify Marketplace](https://marketplace.dify.ai) into your
   workspace.
2. Create a Converter Studio account at [converter.studio](https://converter.studio/sign-up) and make
   an API key on your [account page](https://converter.studio/account#api-keys). Keys start with
   `cvs_live_`, and the page shows a key only once.
3. In Dify, open the plugin (**Plugins** > **Converter Studio**) and set up its authorization: paste
   the API key and leave **Base URL** empty (it defaults to `https://converter.studio/api`). Dify
   checks the key with Converter Studio before it saves it, and stores it encrypted.

### Connection requirements

- The Dify server (the plugin daemon) must reach `https://converter.studio` over HTTPS.
- The plugin reads input files from the links Dify gives it. On a **self-hosted Dify**, set
  `FILES_URL` (or `INTERNAL_FILES_URL`, for example `http://api:5001` with Docker Compose) in Dify's
  `.env` to an address the plugin daemon can reach; without it, a tool answers that Dify gave it a
  link it can't open. Dify Cloud needs nothing.

## Usage

**In a workflow or a chatflow**, add a tool node, pass a file variable (for example a Start node's
file input) to **File**, and use the node's `files` output in the next nodes. For example:

1. **Start** with a file input `document`.
2. **Convert File** with File = `document` and Target Format = `pdf`.
3. **End** (or an **Answer** node in a chatflow) with the tool's `files`.

To read a scanned invoice, use **Extract Text (OCR)** the same way and pass its `text` to an LLM
node.

### What Extract Text makes of each file

| File                                       | Text                                                                                                                                                                       |
| ------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| PDF                                        | Its own text, pages separated by form feeds. A scan, or a PDF whose text layer holds next to nothing (page numbers, a stamp), is read with text recognition (see **OCR**). |
| JPG, PNG, HEIC, WebP, TIFF, BMP            | Read with text recognition. Camera RAW, GIF and AVIF photos are made into a PDF first.                                                                                     |
| DOCX, DOC, ODT, RTF, HTML                  | Markdown with headings, lists and tables (**Text Format** Markdown, the default), or plain text.                                                                           |
| EPUB, MOBI, AZW3, FB2                      | Plain text.                                                                                                                                                                |
| XLSX, XLS, ODS                             | The first sheet as CSV (for another sheet, use Convert File to `csv` with `{"sheet": 2}`).                                                                                 |
| PPTX, PPT, ODP, SVG, EPS, AI               | Made into a PDF first, then its text (two conversions, so twice the credits of one).                                                                                       |
| TXT, Markdown, CSV, JSON, XML, YAML, SRT … | A Dify file is returned as it is, without credits. A link to one is refused: an HTTP Request node reads it.                                                                |
| Audio, video, archives, fonts              | Refused before anything is sent: they have no text to read.                                                                                                                |

**OCR** (text recognition) is set on the node:

- **Automatic** (default): a PDF's own text first. Only when it has none (that first try costs
  nothing) or almost none (more than half of its pages with fewer than 16 letters or digits) is
  the PDF read again with OCR. A PDF's own text costs 1 credit per 50 pages, OCR 1 per 10 pages, and
  the own text is exact.
- **Always**: PDFs go straight to OCR, for scans, or PDFs whose text layer is wrong.
- **Never**: no OCR. A scan comes back as an error, and pictures are refused.

OCR reads up to 50 pages of a PDF. A link whose name does not show its format (a share link) is
tried as the text asked for, and goes by the format Converter Studio finds when that fails (the
failed try costs nothing).

**In an agent**, add the tools to the agent. Dify does not let a model fill a tool's file input, so an
agent converts files it has a link to (**File URL**), and answers questions such as "Which formats
can a HEIC photo be converted to?" with List Formats. The converted file is attached to the agent's
answer. To convert files that users upload in a chat, use a chatflow with a tool node, as above.

### Outputs

- `files`: the converted file, with its name and MIME type.
- `text`: one sentence about the result, or the text itself for a text result (Extract Text, or a
  conversion to TXT, up to 1 MB). On an error, the error and what to do about it.
- `json`: the conversion: `status`, `conversion_id`, `from`, `to`, `input_name`, `input_size`,
  `output_name`, `output_size`, `credits` and `expires_at` (or `error` when it failed). Extract Text
  adds `ocr` (whether text recognition read it) and `text_format` (`md`, `txt` or `csv`); its
  `credits` count every conversion it made.
- Variables `status`, `conversion_id`, `credits`, `error_code` and `error_message`, for an IF/ELSE
  node. `status` is `done`, `failed`, `quoted` (waits for a go-ahead), or the status of a conversion
  still on its way (`queued`, `processing`…).

### Settings

| Setting                                     | Default  | What it does                                                                                                                                                                                                                  |
| ------------------------------------------- | -------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Target Format** (Convert File)            |          | The format to convert to, by ID or extension: `pdf`, `docx`, `jpg`/`jpeg`, `png`, `webp`, `avif`, `mp4`, `mp3`, `txt`, `csv`, `xlsx`, `epub`… See List Formats.                                                               |
| **Options (JSON)** (Convert File)           | none     | Converter Studio settings as a JSON object (below).                                                                                                                                                                           |
| **Language**, **Page Range** (Extract Text) | auto     | The language of the text for OCR (19 languages, or automatic) and, for PDFs and presentations, which pages or slides to read (OCR reads up to 50).                                                                            |
| **OCR** (Extract Text)                      | auto     | `auto` (a PDF's own text first, OCR only for a scan), `always` or `never`. See above.                                                                                                                                         |
| **Text Format** (Extract Text)              | markdown | `markdown`: Word, OpenDocument, RTF and HTML documents keep headings, lists and tables. `text`: plain text. Other files give the same text either way.                                                                        |
| **Level** (Compress PDF)                    | balanced | `light`, `balanced` or `strong`.                                                                                                                                                                                              |
| **Max Credits**                             | 20       | The most credits a conversion may spend on its own. A pricier one (a long video) waits with status `quoted`; start it with Get Conversion and **Confirm**. 0 only prices it.                                                  |
| **Wait (Seconds)**                          | 240      | How long a tool waits for the result (up to 540). A longer conversion goes on; get its file later with Get Conversion and the `conversion_id`.                                                                                |
| **Fail on Error**                           | off      | Off: an error comes back as the tool's text and `status` = `failed`, which an agent can read and a workflow can branch on. On: the node fails, so the workflow's retry and error handling (fail branch, default value) apply. |

### Options (JSON)

Each option applies only to the conversions it is for; Converter Studio leaves out the others. An
unknown name or value is refused with a message. The ones used most:

| Option                               | Values                                    | For                                             |
| ------------------------------------ | ----------------------------------------- | ----------------------------------------------- |
| `quality`                            | `"high"`, `"balanced"`, `"small"`         | video, JPG, WebP, AVIF                          |
| `pageRange`                          | `"1-3, 5"`                                | documents → PDF; PDF → pictures or text         |
| `ocr`, `ocrLanguage`                 | `true`; `"auto"`, `"en"`, `"de"`, `"ja"`… | scanned PDF → DOCX or TXT                       |
| `maxSize`                            | MB, for example `25`                      | MP4 of at most that size                        |
| `maxKb`                              | KB, for example `200`                     | JPG, WebP, AVIF of at most that size            |
| `height`                             | `"1080"`, `"720"`, `"480"`, `"360"`       | video                                           |
| `bitrate`                            | `"64"` to `"320"` (kbps)                  | MP3, AAC, M4A, OGG, Opus, WMA                   |
| `resizeWidth`, `resizeHeight`, `fit` | pixels; `"inside"`, `"cover"`             | pictures                                        |
| `dpi`                                | `"72"`, `"150"`, `"300"`                  | PDF → pictures                                  |
| `pdfA`                               | `true`                                    | documents → PDF/A                               |
| `password`                           | the password                              | locked ZIP, 7Z or RAR (used once, never stored) |

Example: `{"quality": "small", "height": "720"}`. The full list is on
[converter.studio/developers](https://converter.studio/developers).

## Limits and credits

- Conversions use the credits of the account the API key belongs to. Free accounts get new credits
  every day; plans and credit packs are on [converter.studio/pricing](https://converter.studio/pricing).
  A conversion that fails costs nothing.
- The file size and media length limits are those of the account's plan.
- The plugin sends files from Dify of up to 200 MB. For a larger file, give a link in File URL.
- Dify takes files of up to 50 MB from a plugin by default. A larger result comes back as a
  download link instead of a file.
- Results stay at Converter Studio for 6 hours; Get Conversion works for that long.
- One file per call. In a workflow, convert a list of files with an Iteration node.

## Privacy

The files you convert are sent to Converter Studio (`converter.studio`) over HTTPS and processed
under its privacy policy, [converter.studio/privacy](https://converter.studio/privacy): uploads are
deleted when the conversion finishes and results after 6 hours. The plugin stores nothing itself.
The API key goes only to Converter Studio, and never into messages or logs. See the plugin's
[privacy policy](https://github.com/tariksucu/dify-plugin-converter-studio/blob/main/PRIVACY.md).

## Support

Questions and bug reports: [GitHub issues](https://github.com/tariksucu/dify-plugin-converter-studio/issues)
or support@converter.studio.

## License

MIT. Copyright Converter Studio.
