//! Transport smoke probe, not an application UI. Never accepts credentials.
use fh_core::ApiClient;

#[tokio::main]
async fn main() -> std::process::ExitCode {
    match probe().await {
        Ok(()) => std::process::ExitCode::SUCCESS,
        Err(error) => {
            eprintln!("{error}");
            std::process::ExitCode::FAILURE
        }
    }
}

async fn probe() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let client = match args.as_slice() {
        [origin] => ApiClient::new(origin)?,
        [flag, origin] if flag == "--loopback" => ApiClient::for_loopback_development(origin)?,
        _ => return Err("usage: backend_probe [--loopback] BACKEND_ORIGIN".into()),
    };
    let policy = client.features(None).await?;
    println!(
        "features: {} enabled of {}",
        policy.features.values().filter(|value| **value).count(),
        policy.features.len()
    );
    if policy.allows("sports") {
        let sports = client.sports(None).await?;
        println!(
            "sports: {}; events: {}",
            sports.sports.len(),
            sports.total_events
        );
    } else {
        println!("sports unavailable under current guest policy");
    }
    Ok(())
}
