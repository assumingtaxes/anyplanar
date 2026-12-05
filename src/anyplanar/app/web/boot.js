// Opened straight from a folder (e.g. the "Source code" zip) instead of through the app: explain.
if (location.protocol === 'file:') {
  document.addEventListener('DOMContentLoaded', () => {
    document.body.innerHTML = '<div style="max-width:560px;margin:80px auto;padding:0 24px;font:16px/1.55 system-ui,sans-serif;color:#161c24">'
      + '<h1 style="font-size:26px;margin:0 0 12px">This is anyplanar\'s source code</h1>'
      + '<p>This page only works inside the anyplanar app. To get the app, open the latest release on GitHub and, '
      + 'under <b>Assets</b>, download:</p><ul>'
      + '<li><b>Windows:</b> anyplanar-setup-windows.exe</li>'
      + '<li><b>Mac:</b> anyplanar-macos-apple-silicon.zip (M1 and newer) or anyplanar-macos-intel.zip</li>'
      + '<li><b>Linux:</b> anyplanar-linux.tar.gz</li></ul>'
      + '<p style="color:#5b6573">The “Source code” downloads are for developers.</p></div>';
  });
}
