import { finishedWorksiteOverlayPath, worksiteArtGeometry, worksiteTileArtPath } from './art.js';
import { buildingItemLabel } from './building-preview.js';
import { esc } from './format.js';
import { workOrderIconHtml } from './harvest-state.js';
import { buildingOutputs, worksiteOutputs } from './ws-build.js';

export function constructionCardHtml({ row, label, building, resource, action, status, plotBadge, controls = '', detail = '', kind, checkoutKey }) {
  const symbols = building ? buildingOutputs(row || {}, building) : worksiteOutputs(resource);
  const scene = { terrain: row?.terrain, resource, building };
  const geometry = worksiteArtGeometry(scene, { fallback: true });
  const art = geometry ? finishedWorksiteOverlayPath(scene) : worksiteTileArtPath(resource, row?.terrain);
  const icon = symbols.length ? workOrderIconHtml(symbols[0], 'ch-construction-art-fallback') : '';
  const fit = geometry && geometry.r > geometry.l && geometry.base > geometry.t
    ? ` style="--art-width:${100 / (geometry.r - geometry.l)}cqw;--art-height-fit:${100 * geometry.ratio / (geometry.base - geometry.t)}cqh;--art-shift-x:${-geometry.cx * 100}%;--art-shift-y:${-(geometry.t + geometry.base) * 50}%"` : '';
  const visual = art ? `<img class="ch-construction-artwork${fit ? ' is-fitted' : ''}" src="${esc(art)}" alt="" decoding="async"${fit}>` : icon;
  const outputs = symbols.length ? `<ul class="ch-construction-outputs" aria-label="Produces">${symbols.map(symbol =>
    `<li>${workOrderIconHtml(symbol, 'ch-construction-resource-icon')}${esc(symbol === 'BLUEPRINT' ? 'Building blueprints' : buildingItemLabel(symbol))}</li>`).join('')}</ul>` : '';
  return `<div class="ch-worksite-build-row"${checkoutKey ? ` data-ch-key="${esc(checkoutKey)}"` : ''}${kind ? ` data-construction-kind="${esc(kind)}"` : ''}>
    <div class="ch-construction-overview${visual ? ' has-art' : ''}">
      ${visual ? `<div class="ch-construction-art" aria-hidden="true">${visual}</div>` : ''}
      <div class="ch-construction-copy">
        <div class="ch-construction-heading">
          <div class="ch-construction-title"><strong>${esc(label)}</strong>${action ? `<small>${esc(action)}</small>` : ''}</div>
          ${plotBadge ? `<span class="ch-construction-plot">${plotBadge}</span>` : ''}
        </div>
        ${outputs}
        ${status ? `<div class="ch-construction-status" role="status">${status}</div>` : ''}
      </div>
    </div>${controls}${detail}
  </div>`;
}
