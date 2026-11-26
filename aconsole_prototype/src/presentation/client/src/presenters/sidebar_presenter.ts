export class SidebarPresenter {
  render(titles: readonly string[]): string {
    return titles.join("\n");
  }
}
