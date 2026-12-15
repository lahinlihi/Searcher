param([Parameter(Mandatory=$true)][string]$Document)
# Local, read-only Korean OCR for image-only PDFs. No shell commands from document text.
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$null = [Windows.Data.Pdf.PdfDocument, Windows.Data.Pdf, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage.Streams, ContentType=WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Globalization, ContentType=WindowsRuntime]
$methods = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 }
$asTask = $methods | Where-Object { $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1
$asAction = $methods | Where-Object { $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncAction' } | Select-Object -First 1
function Wait-DocumentOperation($operation, [Type]$resultType) {
    $task = $asTask.MakeGenericMethod($resultType).Invoke($null, @($operation))
    $task.GetAwaiter().GetResult()
}
$lang = [Windows.Globalization.Language]::new('ko')
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
if ($null -eq $engine) { exit 2 }
$file = Wait-DocumentOperation ([Windows.Storage.StorageFile]::GetFileFromPathAsync($Document)) ([Windows.Storage.StorageFile])
$pdf = Wait-DocumentOperation ([Windows.Data.Pdf.PdfDocument]::LoadFromFileAsync($file)) ([Windows.Data.Pdf.PdfDocument])
if ($pdf.IsPasswordProtected -or $pdf.PageCount -lt 1 -or $pdf.PageCount -gt 25) { exit 2 }
$parts = [System.Collections.Generic.List[string]]::new()
for ($index=0; $index -lt [Math]::Min([int]$pdf.PageCount,3); $index++) {
    $page = $pdf.GetPage($index)
    $stream = [Windows.Storage.Streams.InMemoryRandomAccessStream]::new()
    $bitmap = $null
    try {
        $options = [Windows.Data.Pdf.PdfPageRenderOptions]::new()
        if ($page.Size.Width -le 0 -or $page.Size.Height -le 0) { exit 2 }
        $scale = 2100 / [Math]::Max($page.Size.Width,$page.Size.Height)
        $options.DestinationWidth = [Math]::Max(1,[int]($page.Size.Width * $scale))
        $options.DestinationHeight = [Math]::Max(1,[int]($page.Size.Height * $scale))
        $render = $page.RenderToStreamAsync($stream, $options)
        $null = $asAction.Invoke($null, @($render)).GetAwaiter().GetResult()
        $stream.Seek(0)
        $decoder = Wait-DocumentOperation ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap = Wait-DocumentOperation ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $result = Wait-DocumentOperation ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        foreach ($line in $result.Lines) { $parts.Add($line.Text) }
    } finally {
        if ($bitmap) { $bitmap.Dispose() }
        $stream.Dispose()
        $page.Dispose()
    }
}
[IO.File]::WriteAllLines([IO.Path]::ChangeExtension($Document, '.txt'), $parts.ToArray(), [Text.UTF8Encoding]::new($false))
