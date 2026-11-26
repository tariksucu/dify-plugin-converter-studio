# Privacy Policy: Converter Studio plugin for Dify

Last updated: November 25, 2026. Plugin version 0.2.0.

This policy explains how the Converter Studio plugin for Dify ("the plugin"), published by
[Converter Studio](https://converter.studio), handles data. How Converter Studio itself handles the
files it converts is described in its privacy policy:
[converter.studio/privacy](https://converter.studio/privacy).

## What the plugin sends, and where

The plugin sends data only to Converter Studio: `converter.studio`, or the Base URL set in the
plugin's authorization. It contacts no other third party.

- **The files you convert.** When a tool runs, the plugin reads the file from Dify (through the link
  Dify gives the plugin) and uploads it over HTTPS to Converter Studio for conversion. With a File
  URL instead of a file, the plugin sends the link, and Converter Studio downloads the file from it.
  The converted file is downloaded back into Dify as the tool's output. Extract Text may convert a
  file twice (a PDF's own text, then text recognition when it has none; or a presentation to a PDF,
  then its text): the file, or the PDF made of it, is then uploaded once more. A file that is text
  already (TXT, Markdown, CSV, JSON, XML, YAML, subtitles) is returned by Extract Text as it is,
  without being sent.
- **Conversion settings:** the target format, the options you set (for example a page range, a
  quality, or the password of a locked archive) and the credit limit.
- **Your API key.** Dify stores it as an encrypted credential of the plugin. The plugin sends it only
  to Converter Studio, in the `Authorization` header of API requests. It never sends the key with
  uploads or downloads (those links carry their own one-time tokens), and never writes it into
  messages, results, errors or logs.
- **The plugin's name and version** (`X-Converter-Studio-Client: dify/0.2.0`), which Converter Studio
  records with each conversion to count how its integrations are used. It carries nothing about
  you, your workspace or your files.

## What the plugin stores

Nothing. It holds a file in memory only while a tool runs. It collects no analytics or telemetry,
does not profile users, and does not sell or share data. Dify keeps tool inputs and outputs
according to your Dify workspace's own settings.

## What Converter Studio stores

Under [Converter Studio's privacy policy](https://converter.studio/privacy): the uploaded file is
deleted as soon as the conversion finishes, and the converted file 6 hours after it is ready (API
conversions keep it that long so a tool can fetch it). An archive's password is used for that
conversion only and never stored. The account the API key belongs to keeps a short history of its
conversions (file names, formats and credits) and an API key's name and last use; you can delete
keys and the account on [your account page](https://converter.studio/account).

## Contact

Converter Studio: [support@converter.studio](mailto:support@converter.studio),
[converter.studio](https://converter.studio). Issues with the plugin:
[github.com/tariksucu/dify-plugin-converter-studio/issues](https://github.com/tariksucu/dify-plugin-converter-studio/issues).
