$ProgressPreference = 'SilentlyContinue'
$ErrorActionPreference = 'Stop'
$session = New-Object Microsoft.PowerShell.Commands.WebRequestSession
while ($line = [Console]::In.ReadLine()) {
    try {
        $request = $line | ConvertFrom-Json
        if ($request.path -notin @('/api/arena','/api/move','/api/logs','/api/rounds')) { throw 'Unsupported API path' }
        if ($request.method -notin @('GET','POST')) { throw 'Unsupported method' }
        $parameters = @{
            Uri = 'https://' + $env:DATSESCAPE_API_HOST + $request.path
            MaximumRedirection = 0
            Method = $request.method
            Headers = @{'X-Auth-Token'=$env:DATSESCAPE_TOKEN}
            TimeoutSec = [int]$request.timeout
            UseBasicParsing = $true
            WebSession = $session
        }
        if ($null -ne $request.body) {
            $parameters.Body = $request.body | ConvertTo-Json -Compress -Depth 100
            $parameters.ContentType = 'application/json'
        }
        $response = Invoke-WebRequest @parameters
        $output = @{status=[int]$response.StatusCode; response=($response.Content | ConvertFrom-Json)}
        [Console]::Out.WriteLine(($output | ConvertTo-Json -Compress -Depth 100))
    } catch {
        $httpResponse = $_.Exception.Response
        if ($null -ne $httpResponse -and $null -ne $httpResponse.StatusCode) {
            try {
                $raw = $httpResponse.Content.ReadAsStringAsync().GetAwaiter().GetResult()
                $payload = $raw | ConvertFrom-Json
                [Console]::Out.WriteLine((@{status=[int]$httpResponse.StatusCode;response=$payload} | ConvertTo-Json -Compress -Depth 100))
                continue
            } catch { }
        }
        # Do not expose headers, the token, or an entire exception request dump.
        [Console]::Out.WriteLine((@{error=$_.Exception.GetType().Name} | ConvertTo-Json -Compress))
    }
}
