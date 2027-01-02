// Leaves the small helper that offers the second address when this one stops answering (ceres/route_fallback.py).
{
  const second = document.currentScript?.dataset.second;
  if (second && second !== window.location.origin && 'serviceWorker' in navigator) {
    navigator.serviceWorker.register('/route-fallback.js').catch(() => {}); // the page works without it
  }
}
