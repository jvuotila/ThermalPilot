/* Shared dashboard title typography, based on the away calendar card. */
export const cardHeaderStyle = `
  .card-header{
    color:var(--ha-card-header-color,var(--primary-text-color,#212121));
    text-align:var(--ha-stack-title-text-align,start);
    font-family:var(--ha-card-header-font-family,inherit);
    font-size:var(--ha-card-header-font-size,var(--ha-font-size-2xl,24px));
    font-weight:var(--ha-font-weight-normal,400);
    letter-spacing:-.012em;line-height:var(--ha-line-height-condensed,1.2);
    margin:0;padding:24px 16px 16px;overflow-wrap:anywhere;
  }
`;
