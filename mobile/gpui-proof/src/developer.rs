use super::*;

impl Screen {
    pub(super) fn render_developer(
        &mut self,
        _window: &mut gpui::Window,
        cx: &mut gpui::Context<Self>,
    ) -> impl IntoElement {
        let mut list = gpui::div().flex().flex_col().gap_3();
        let query = self.state.query.to_lowercase();
        for (name, events) in &self.state.sports {
            if !name.to_lowercase().contains(&query) {
                continue;
            }
            list = list.child(
                gpui::div()
                    .flex()
                    .justify_between()
                    .p_4()
                    .rounded_lg()
                    .bg(gpui::rgb(0x142b31))
                    .child(name.clone())
                    .child(
                        gpui::div()
                            .text_color(gpui::rgb(0x8ce0b4))
                            .child(format!("{events} events")),
                    ),
            );
        }
        gpui::div()
            .id("sports-screen")
            .size_full()
            .overflow_y_scroll()
            .bg(gpui::rgb(0x091a20))
            .text_color(gpui::rgb(0xf2f5ef))
            .font_family("Roboto")
            .flex()
            .flex_col()
            .p_6()
            .gap_5()
            .child(
                gpui::div()
                    .text_sm()
                    .text_color(gpui::rgb(0x8ce0b4))
                    .child("FOOTBALL HERITAGE"),
            )
            .child(gpui::div().text_3xl().child("The game, in focus."))
            .child(
                gpui::div()
                    .text_color(gpui::rgb(0xabbdbb))
                    .child("Your sports catalogue. Direct from Football Heritage."),
            )
            .child(gpui::div().h(gpui::px(1.0)).bg(gpui::rgb(0x284047)))
            .child(gpui::div().text_lg().child("Sports"))
            .child(gpui::div().text_sm().text_color(gpui::rgb(0xabbdbb)).child(
                if self.state.status.is_empty() {
                    "Choose your backend below to load available sports.".to_owned()
                } else {
                    self.state.status.clone()
                },
            ))
            .child(list)
            .child(
                gpui::div()
                    .id("touch-proof")
                    .mt_4()
                    .p_4()
                    .rounded_lg()
                    .bg(gpui::rgb(0x214338))
                    .child(format!("Native touch check: {}", self.state.taps))
                    .on_mouse_down(
                        gpui::MouseButton::Left,
                        cx.listener(|this, _, _, cx| {
                            if let Ok(mut state) = STATE.lock() {
                                state.taps = state.taps.saturating_add(1);
                                this.state = state.clone();
                            }
                            cx.notify();
                        }),
                    ),
            )
            .child(
                gpui::div()
                    .text_sm()
                    .text_color(gpui::rgb(0xd2ba77))
                    .child("Stay in control. Only play what you can afford."),
            )
    }
}
