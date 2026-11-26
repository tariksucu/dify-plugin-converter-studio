# Changelog

## 0.2.0 - Unreleased

Extract Text reads every kind of file it names, at the lowest price, and gives Markdown for an LLM.

- **OCR only when needed.** Extract Text used to read every PDF with text recognition (OCR): 1
  credit per 10 pages instead of 1 per 50, slower, and less exact than the PDF's own text. A new
  **OCR** setting decides: `auto` (default) takes a PDF's own text first and reads it with OCR only
  when it has none (that first try costs nothing) or almost none (more than half of its pages with
  fewer than 16 letters or digits, as in a scan with page numbers in its text layer); `always`
  goes straight to OCR; `never` uses no OCR (a scan comes back as an error, pictures are refused).
  Pictures are read with OCR as before.
- **Markdown.** A new **Text Format** setting: `markdown` (default) gives Word, OpenDocument, RTF
  and HTML documents as Markdown (Pandoc's, with headings, lists and tables), `text` as plain text.
  PDFs, pictures and e-books give plain text either way. Markdown is the default because the tool
  is made for LLM nodes and the plugin had no users before this version.
- **Presentations and spreadsheets work.** PPTX, PPT and ODP (and SVG, EPS, AI) used to fail, as
  Converter Studio has no conversion from them to text: they are now made into a PDF, then read
  (two conversions; the page range picks slides in the first). XLSX, XLS and ODS give their first
  sheet as CSV. Camera RAW, GIF and AVIF photos go through a PDF to OCR.
- **Refused before anything is sent:** audio, video, archives and fonts (no text to read), and
  pictures with OCR `never`. A Dify file that is text already (TXT, Markdown, CSV, JSON, XML, YAML,
  subtitles) is returned as it is, without credits; a link to one is refused with what to use.
- A link whose name does not show its format is converted by the format Converter Studio finds,
  when the first try cannot be made of it (that try costs nothing).
- The tool's `json` adds `ocr` and `text_format`, and its `credits` count every conversion it made.
- The tool waits for all its conversions within **Wait (Seconds)** together.

## 0.1.0 - 2026-11-23

First release: Convert File, Extract Text (OCR), Compress PDF, List Formats and Get Conversion.
