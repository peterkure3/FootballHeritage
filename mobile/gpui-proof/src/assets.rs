use gpui_mobile::gpui;
use std::borrow::Cow;

pub struct Assets;
impl gpui::AssetSource for Assets {
    fn load(&self, path: &str) -> gpui::Result<Option<Cow<'static, [u8]>>> {
        let bytes: Option<&'static [u8]> = match path {
            "chevron.svg"=>Some(br##"<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="m6 9 6 6 6-6" fill="none" stroke="#000" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>"##),
            "stadium.jpg"=>Some(include_bytes!("../assets/stadium.jpg")),
            "logo.svg"=>Some(include_bytes!("../assets/logo.svg")),
            "arsenal.png"=>Some(include_bytes!("../assets/arsenal.png")),
            "chelsea.png"=>Some(include_bytes!("../assets/chelsea.png")),
            "real.png"=>Some(include_bytes!("../assets/real.png")),
            "barcelona.png"=>Some(include_bytes!("../assets/barcelona.png")),
            "liverpool.png"=>Some(include_bytes!("../assets/liverpool.png")),
            "city.png"=>Some(include_bytes!("../assets/city.png")),
            "back.svg"=>Some(br##"<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="M19 12H5m7-7-7 7 7 7" fill="none" stroke="#000" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>"##),
            "bell.svg"=>Some(br##"<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="M5 17h14l-2-3V9a5 5 0 0 0-10 0v5zm5 3h4" fill="none" stroke="#000" stroke-width="1.7" stroke-linejoin="round"/></svg>"##),
            "profile.svg"=>Some(br##"<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9" fill="none" stroke="#000" stroke-width="1.7"/><circle cx="12" cy="9" r="3" fill="none" stroke="#000" stroke-width="1.7"/><path d="M6 19c0-7 12-7 12 0" fill="none" stroke="#000" stroke-width="1.7"/></svg>"##),
            "ball.svg"=>Some(br##"<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9" fill="none" stroke="#000" stroke-width="1.7"/><path d="m12 7 5 4-2 6H9l-2-6zm0-4v4m9 1-4 3m2 10-3-4M5 20l4-3M3 8l4 3" fill="none" stroke="#000" stroke-width="1.5"/></svg>"##),
            "star.svg"=>Some(br##"<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="m12 3 3 6 7 1-5 5 1 7-6-3-6 3 1-7-5-5 7-1z" fill="none" stroke="#000" stroke-width="1.7" stroke-linejoin="round"/></svg>"##),
            "download.svg"=>Some(br##"<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="M12 3v12m-5-5 5 5 5-5M4 15v6h16v-6" fill="none" stroke="#000" stroke-width="1.7" stroke-linejoin="round"/></svg>"##),
            "settings.svg"=>Some(br##"<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="m9 3 6 0 1 3 3 1 2 5-2 5-3 1-1 3H9l-1-3-3-1-2-5 2-5 3-1z" fill="none" stroke="#000" stroke-width="1.7"/><circle cx="12" cy="12" r="3" fill="none" stroke="#000" stroke-width="1.7"/></svg>"##),
            "help.svg"=>Some(br##"<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9" fill="none" stroke="#000" stroke-width="1.7"/><path d="M9 9a3 3 0 1 1 4 3c-1 1-1 1-1 3m0 2v1" fill="none" stroke="#000" stroke-width="1.7"/></svg>"##),
            "shield.svg"=>Some(br##"<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="m12 2 9 4v6c0 6-9 10-9 10S3 18 3 12V6zM8 12l3 3 5-6" fill="none" stroke="#000" stroke-width="1.7" stroke-linejoin="round"/></svg>"##),
            "code.svg"=>Some(br##"<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="m8 6-6 6 6 6m8-12 6 6-6 6m-3-15-2 18" fill="none" stroke="#000" stroke-width="1.7" stroke-linejoin="round"/></svg>"##),
            _=>None,
        };
        Ok(bytes.map(Cow::Borrowed))
    }
    fn list(&self, _path: &str) -> gpui::Result<Vec<gpui::SharedString>> {
        Ok(vec![])
    }
}
