use actix_web::{
    body::BoxBody,
    dev::{forward_ready, Service, ServiceRequest, ServiceResponse, Transform},
    web, Error,
};
use futures_util::future::LocalBoxFuture;
use std::future::{ready, Ready};
use std::rc::Rc;

use crate::monitoring::MonitoringService;

/// Middleware that records request/error metrics for observability
pub struct Metrics {
    monitoring: web::Data<MonitoringService>,
}

impl Metrics {
    pub fn new(monitoring: web::Data<MonitoringService>) -> Self {
        Self { monitoring }
    }
}

impl<S, B> Transform<S, ServiceRequest> for Metrics
where
    S: Service<ServiceRequest, Response = ServiceResponse<B>, Error = Error> + 'static,
    S::Future: 'static,
    B: actix_web::body::MessageBody + 'static,
{
    type Response = ServiceResponse<BoxBody>;
    type Error = Error;
    type InitError = ();
    type Transform = MetricsMiddleware<S>;
    type Future = Ready<Result<Self::Transform, Self::InitError>>;

    fn new_transform(&self, service: S) -> Self::Future {
        ready(Ok(MetricsMiddleware {
            service: Rc::new(service),
            monitoring: self.monitoring.clone(),
        }))
    }
}

pub struct MetricsMiddleware<S> {
    service: Rc<S>,
    monitoring: web::Data<MonitoringService>,
}

impl<S, B> Service<ServiceRequest> for MetricsMiddleware<S>
where
    S: Service<ServiceRequest, Response = ServiceResponse<B>, Error = Error> + 'static,
    S::Future: 'static,
    B: actix_web::body::MessageBody + 'static,
{
    type Response = ServiceResponse<BoxBody>;
    type Error = Error;
    type Future = LocalBoxFuture<'static, Result<Self::Response, Self::Error>>;

    forward_ready!(service);

    fn call(&self, req: ServiceRequest) -> Self::Future {
        let started = std::time::Instant::now();
        let method = req.method().to_string();
        let request_id = uuid::Uuid::new_v4().to_string();
        let service = self.service.clone();
        let monitoring = self.monitoring.clone();
        monitoring.increment_requests();

        Box::pin(async move {
            match service.call(req).await {
                Ok(mut res) => {
                    let route = res
                        .request()
                        .match_pattern()
                        .unwrap_or_else(|| "unmatched".into());
                    res.headers_mut().insert(
                        actix_web::http::header::HeaderName::from_static("x-request-id"),
                        actix_web::http::header::HeaderValue::from_str(&request_id)
                            .expect("UUID is a valid header"),
                    );
                    tracing::info!(
                        method,
                        route,
                        request_id,
                        status = res.status().as_u16(),
                        duration_ms = started.elapsed().as_secs_f64() * 1000.0,
                        "http_request"
                    );
                    if res.status().is_server_error() {
                        monitoring.increment_errors();
                    }
                    Ok(res.map_into_boxed_body())
                }
                Err(err) => {
                    tracing::info!(
                        method,
                        request_id,
                        status = err.as_response_error().status_code().as_u16(),
                        duration_ms = started.elapsed().as_secs_f64() * 1000.0,
                        "http_request"
                    );
                    monitoring.increment_errors();
                    Err(err)
                }
            }
        })
    }
}
