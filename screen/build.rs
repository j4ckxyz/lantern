// SPDX-License-Identifier: GPL-3.0-only
fn main() {
    // Fonts are embedded as files and drawn at run time (parley), so any text Hermes sends is
    // covered, not only the glyphs known when building.
    let config = slint_build::CompilerConfiguration::new().embed_resources(slint_build::EmbedResourcesKind::EmbedFiles);
    slint_build::compile_with_config("ui/app.slint", config).expect("the .slint files compile");
}
